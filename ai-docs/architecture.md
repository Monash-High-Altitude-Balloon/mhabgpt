# Architecture

## Overview

MHAB-GPT answers MHAB's Google Drive questions inside Slack. The front end is
a Slack bot (`slack-bot/`); retrieval runs through the read-only Google Drive
sidecar (`drive-search/`), and answers are generated through a raw
OpenAI-compatible chat-completions gateway (`LLM_BASE_URL`) — for the test
phase the team's self-hosted endpoint. Open WebUI (the earlier branded-UI
front end) and the self-hosted LiteLLM gateway were retired in `0.3.0`; see
[ADR-0006](decisions/0006-slack-bot-frontend-supersedes-open-webui.md).

The production host is the **MHAB NUC** in the home rack's DMZ
(`business-dmz`, `10.70.0.10/24`). The DMZ firewall drops inbound traffic and
private-destination forwarding, so the whole deployment is **outbound-only**:
Slack Socket Mode (WSS to `slack.com`), the LLM gateway host
(`api.weiweiwei.net`), the Google Drive API, and a systemd-timer poll of
`github.com`/`ghcr.io`. Nothing
is published to the host, no TLS is terminated locally, and there is no
inbound webhook.

```text
Slack workspace
   ▲  Socket Mode: outbound WSS (public 443)
   │
┌──┴──────────────────────────── NUC "business-dmz" ─────────────────────────┐
│  Docker Compose stack (outbound-only; nothing published to the host)       │
│                                                                            │
│  slack-bot ──HTTP──► drive-search:8091 ──HTTPS──► Google Drive API         │
│      │     (Compose net `retrieval`, bearer token; drive.readonly,         │
│      │      fixed root, metadata-only SQLite/FTS5 index)                   │
│      └──HTTPS──► LLM gateway /v1 (OpenAI-compatible chat completions)      │
│                                                                            │
│  systemd timer mhabgpt-deploy (≈ every 2 min) ──HTTPS──► github.com fetch  │
│                                                   └─────► ghcr.io pull     │
└─────────────────────────────────────────────────────────────────────────────┘
```

## Components, owners and contract

| Component | Directory | Owner | Owns |
| --- | --- | --- | --- |
| Engine | `drive-search/` | Engine developer (@wzha0190) | Drive index and search, ranking, extraction, and (per ADR-0009) the planner and answer model calls, citations and fail-closed behaviour |
| Slack bot | `slack-bot/` | Slack bot developer (@alper-a1) | Socket Mode, event filtering and allowlists, thread locks and history, the status message, Slack rendering |
| Contract | `drive-search/src/mhab_drive_search/schemas.py` | Both | Request, response, event and error schemas |
| Deployment | `deploy/`, `.github/` | Both | Compose, scripts, CI, release |

The bot reaches the engine only over its authenticated HTTP API on the
Compose network. [ADR-0009](decisions/0009-engine-owns-the-answer-pipeline.md)
moves the whole answer pipeline into the engine behind one endpoint,
`POST /answer/stream`. The engine implements it (`answer.py`); until the bot
has switched to it, the bot still runs its own copy of the pipeline described
below against the engine's retrieval endpoints.
Branches and environments are in
[ADR-0008](decisions/0008-dev-branch-and-environments.md) and `AGENTS.md`.

## Retrieval pipeline (in the bot)

Per qualifying Slack event (mention in an allowlisted channel, or DM):

1. Resolve thread history into a bounded prompt (`MAX_HISTORY_TOKENS`,
   newest-first).
2. `POST /candidates/stream` — metadata shortlist (limit `CANDIDATE_LIMIT`),
   SSE progress feeds the in-thread status message.
3. A planner LLM call on the model backend (`PLANNER_REASONING_EFFORT=none`
   on the HTTP backend) selects at most
   `MAX_SELECTED_FILES` file IDs plus optional expansion queries; invalid JSON
   falls back to shortlist order, never to "no retrieval".
4. `POST /retrieve/selected/stream` — the sidecar revalidates scope,
   downloads/extracts in parallel, and returns ranked passages inside its
   evidence-token budget. One bounded follow-up round runs when the first
   selection produced no extractable evidence.
5. An answer LLM call on the model backend (`ANSWER_REASONING_EFFORT=low` on
   the HTTP backend) with the
   evidence injected as a system message instructing citations of Drive
   title, modified time, and URL.
6. The answer is posted in-thread; the status message is edited through the
   sidecar's progress phases and deleted before the answer appears.

Invariants (binding, `AGENTS.md`): **retrieve before every generation** and
**fail closed** (sidecar stopped/error → visible in-thread error, never a
memory answer), `drive.readonly` only, fixed root, metadata-only index,
document bodies memory-only.

## Bot runtime rules

- Ignore bot echoes and message subtypes; channels answer `app_mention`, DMs
  answer `message.im`.
- One question at a time per channel/thread (an in-process lock): a second
  question gets a "still working" reply rather than a parallel pipeline.
- Empty allowlists mean "answer everything" (test phase); `SLACK_NON_ALLOWED_BEHAVIOR`
  chooses silence or a polite notice for non-allowlisted channels.
- A loopback `/health` endpoint reports `status`, `websocket_connected`,
  `drive_service_ok` and `last_answer_at` for the Compose healthcheck.
- Gateway limits (HTTP 429 or 5xx, including the gateway's own upstream
  blips) retry with exponential backoff and jitter; exhaustion posts a
  friendly error with the retry count — never a silent non-reply.

## Standards-first rule

Implementation must prefer documented upstream features, official Google
APIs, and maintained components. Custom glue is permitted only where a stated
requirement is not met, and it must be the smallest replaceable adapter. This
rule is binding in `AGENTS.md` and explained in
[ADR-0004](decisions/0004-standards-first-integration.md).

- The **sidecar** is one exception: mandatory live retrieval with a fixed
  root cannot be done by a manual picker or model-selected tools.
- The **bot** is the second: a native Slack/Drive connector cannot enforce
  retrieve-before-generate, and plain Events API needs an inbound URL, which
  the DMZ posture forbids — so a Socket Mode bot owning the pipeline is the
  minimal glue (ADR-0006).
- The **poll-merge deployer** (systemd timer + `auto-deploy.sh`) is the third:
  the only container-native standard pull mechanism that needs no inbound
  connection. The `:main-<shortsha>` merge tags are the documented exception
  to "immutable release tags only" (still content-addressed by SHA).

## Repository layout

```text
mhabgpt/
|-- slack-bot/                    # Slack front end (bot, pipeline, LLM gateway client)
|   `-- Dockerfile                # Minimal Linux bot image (python:3.11-slim)
|-- drive-search/                 # Read-only Google Drive sidecar source
|   `-- Dockerfile                # Minimal Linux sidecar image
|-- deploy/
|   |-- compose.yaml              # Outbound-only two-service topology
|   |-- scripts/                  # Preflight, deploy, auto-deploy, smoke, backup
|   |-- systemd/                  # mhabgpt-deploy.{service,timer}
|   `-- secrets/*.example         # Safe configuration templates only
|-- .github/workflows/            # CI, publish-main (merge), release (tags)
|-- .github/CODEOWNERS            # Path owners; required reviewers on main
|-- AGENTS.md                     # Binding rules for people and agents (read first)
|-- ai-docs/                      # Maintainer and operator documentation
|-- .gitignore
`-- README.md
```

## Persistence boundaries

- `drive-search-state` volume: the POSIX mode-0600 OAuth refresh token.
- `drive-search-cache` volume: the metadata-only SQLite/FTS5 index
  (rebuildable; refreshed through the Drive Changes API).
- The **bot is stateless**: conversation history comes from the Slack thread
  itself (fetched via `conversations.replies`), so a container restart loses
  nothing.
- Document content is never a persistence boundary: it is fetched and
  extracted in memory for one request.
- The retired `open-webui-data` volume (chats, uploads, secret key) is cold
  data; keep it for one release after cutover, then remove it.

## Network and security boundary

- Nothing is published to the host; both services bind container interfaces
  on the unpublished `retrieval` network. The sidecar keeps its bearer token
  even though its port is unreachable from outside.
- Egress (public 443 only): `slack.com`/`*.slack.com` (WSS + web API),
  the LLM gateway host (`api.weiweiwei.net`), Google (`*.googleapis.com`),
  `github.com`, `ghcr.io` (plus
  `*.blob.core.windows.net` redirects).
- Prompts and retrieved passages leave the NUC to Slack (message history) and
  the LLM gateway (test phase, real data accepted; a NUC-resident local LLM
  would later keep them on-device). The sidecar itself retains no document content.
- Registry pulls use a read-only GHCR credential stored in Docker on the NUC,
  never in Git or `.env`.
