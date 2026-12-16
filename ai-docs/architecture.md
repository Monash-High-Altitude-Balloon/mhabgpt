# Architecture

## Overview

MHAB-GPT answers MHAB's Google Drive questions inside Slack. The front end is
a Slack bot (`slack-bot/`). The engine (`drive-search/`) runs the whole
grounded-answer pipeline: read-only Google Drive retrieval plus two calls to a
raw OpenAI-compatible chat-completions gateway (`MHAB_LLM_BASE_URL`) — for the
test phase the team's self-hosted endpoint. Open WebUI (the earlier branded-UI
front end) and the self-hosted LiteLLM gateway were retired in `0.3.0`; see
[ADR-0006](decisions/0006-slack-bot-frontend-supersedes-open-webui.md).

The production host is the **MHAB NUC** in a DMZ (its address and network
details are deployment identifiers and stay in private configuration). The DMZ
firewall drops inbound traffic and private-destination forwarding, so the
whole deployment is **outbound-only**: Slack Socket Mode (WSS to `slack.com`),
the LLM gateway host, the Google Drive API, and a systemd-timer poll of
`github.com`/`ghcr.io`. Nothing
is published to the host, no TLS is terminated locally, and there is no
inbound webhook.

```text
Slack workspace
   ▲  Socket Mode: outbound WSS (public 443)
   │
┌──┴──────────────────────────── MHAB NUC (DMZ) ─────────────────────────────┐
│  Docker Compose stack (outbound-only; nothing published to the host)       │
│                                                                            │
│  slack-bot ──HTTP──► drive-search:8091 ──HTTPS──► Google Drive API         │
│            (Compose net `retrieval`,   │  (drive.readonly, fixed root,     │
│             bearer token,              │   metadata-only SQLite/FTS5)      │
│             POST /answer/stream SSE)   └──HTTPS──► LLM gateway /v1         │
│                                            (planner + answer calls)        │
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
Compose network: one endpoint, `POST /answer/stream`
([ADR-0009](decisions/0009-engine-owns-the-answer-pipeline.md)). The engine
holds the Drive token and the only model gateway key.
Branches and environments are in
[ADR-0012](decisions/0012-single-production-branch.md) and `AGENTS.md`.

## Answer pipeline (in the engine)

Per qualifying Slack event (mention in an allowlisted channel, or DM), the bot
reads the thread, strips its own mention, reads recent channel history with the
Slack bot token as untrusted background (ADR-0010), searches Slack messages
with the question for older discussion from the workspace's public channels
(ADR-0013), and
sends the conversation to `POST /answer/stream`
([contract](api.md#answer-stream)). The engine:

1. Trims the history to `MHAB_LLM_MAX_HISTORY_TOKENS`, newest turns first, the
   optional channel context to `MHAB_LLM_CONTEXT_TOKEN_BUDGET`, and the
   optional search results to `MHAB_LLM_SEARCH_TOKEN_BUDGET`.
2. Builds the metadata shortlist (`MHAB_DRIVE_METADATA_CANDIDATE_LIMIT`), with
   Drive full-text matches merged in.
3. Calls the planner model (`MHAB_LLM_PLANNER_REASONING_EFFORT=none`) to pick
   at most `MHAB_DRIVE_MAX_DOCUMENTS` file IDs plus optional expansion
   queries; invalid JSON falls back to shortlist order, never to "no
   retrieval".
4. Revalidates scope, downloads and extracts the selected files in parallel,
   and ranks passages inside the evidence-token budget. One bounded follow-up
   round runs when the first selection produced no extractable evidence.
5. Calls the answer model (`MHAB_LLM_ANSWER_REASONING_EFFORT=low`) with the
   evidence injected as a system message requiring citations of Drive title,
   modified time, and URL.

Throughout, it streams `progress` events (at least every 10 seconds), then one
`answer` or one `error` with a stable `code`. The bot edits its in-thread
status message from the progress events (at most every 3 seconds within a
phase), deletes it, and posts the answer as Slack blocks (markdown plus one
image block per rendered display formula; Slack shows no LaTeX, so the bot
renders math to small PNGs, or to Unicode text when images are off or an
upload fails), or maps the error code to a fail-closed notice.

Invariants (binding, `AGENTS.md`): **retrieve before every generation** and
**fail closed** (engine or Drive unavailable → visible in-thread error, never a
memory answer; the bot itself has no model client), `drive.readonly` only, fixed root, metadata-only index,
document bodies memory-only.

## Bot runtime rules

- Ignore bot echoes and message subtypes; channels answer `app_mention`, DMs
  answer `message.im`.
- With `SLACK_CONTEXT_ENABLED`, read recent history of the channel with the bot
  token (`conversations.history`), drop the app's own messages, and send the
  rest as `context`; a failed read is logged and the answer continues
  ([ADR-0010](decisions/0010-slack-channel-context-with-bot-token.md)).
- With `SLACK_SEARCH_ENABLED`, run the question through the Real-time Search
  API (`assistant.search.context`) with the bot token and the asking event's
  `action_token` (most relevant first, at most `SLACK_SEARCH_LIMIT`), drop the
  app's own messages and the asking conversation, and send the hits as
  `search`; a failed search is logged and the answer continues
  ([ADR-0013](decisions/0013-slack-message-search.md)).
- One question at a time per channel/thread (an in-process lock): a second
  question gets a "still working" reply rather than a parallel pipeline.
- Empty allowlists mean "answer everything" (test phase); `SLACK_NON_ALLOWED_BEHAVIOR`
  chooses silence or a polite notice for non-allowlisted channels.
- A loopback `/health` endpoint reports `status`, `websocket_connected`,
  `drive_service_ok` (engine `ready` and `answer_configured`) and
  `last_answer_at` for the Compose healthcheck.
- Slack renders no LaTeX, so the bot converts math in answers: display math
  becomes small uploaded PNG image blocks (`SLACK_MATH_IMAGES`, `files:write`),
  inline math becomes Unicode text; any render or upload failure degrades the
  answer to text instead of failing the thread (ADR-0011).
- Engine error codes map to notices: `retrieval_unavailable` and the bot-side
  `engine_unreachable` (connection failure, non-200, or a stream without an
  answer) post fail-closed errors; `model_busy` names the engine's retry
  count; anything else posts a generic error. One answer may take up to
  `ENGINE_TIMEOUT_SECONDS` (default 300).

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
|-- slack-bot/                    # Slack front end (Socket Mode adapter, engine client)
|   `-- Dockerfile                # Minimal Linux bot image (python:3.11-slim)
|-- drive-search/                 # Engine: Drive retrieval and the answer pipeline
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
  the LLM gateway host (from private configuration), Google (`*.googleapis.com`),
  `github.com`, `ghcr.io` (plus
  `*.blob.core.windows.net` redirects).
- Prompts and retrieved passages leave the NUC to Slack (message history) and
  the LLM gateway (test phase, real data accepted; a NUC-resident local LLM
  would later keep them on-device). The sidecar itself retains no document content.
- Registry pulls use a read-only GHCR credential stored in Docker on the NUC,
  never in Git or `.env`.
