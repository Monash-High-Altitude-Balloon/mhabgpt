# OpenCode model integration

## Purpose

MHAB-GPT answers Slack questions through OpenCode's free `*-free` models.
Two backends share one interface (planner and answer calls take the same
messages and retry policy):

| Backend | `MODEL_BACKEND` | How it calls the model | When |
| --- | --- | --- | --- |
| OpenCode CLI (default) | `cli` | The bundled `opencode` CLI against an in-container `opencode serve` | The free `*-free` tier is an in-OpenCode benefit: the CLI answers keyless with the generous quota |
| OpenCode Zen HTTP | `http` | `POST /chat/completions` with `OPENCODE_API_KEY` | Direct API use; external clients are strongly rate-limited or refused on free models |

Two model slots are independently configurable:

| Slot | Default | Role |
| --- | --- | --- |
| `SLACK_PLANNER_MODEL` | `mimo-v2.6-flash-free` | Selects ≤5 file IDs from the shortlist (JSON only) |
| `SLACK_ANSWER_MODEL` | `mimo-v2.6-flash-free` | Grounded answer with Drive citations |

Model ids may be bare (`mimo-v2.6-flash-free`, which the CLI backend prefixes
with `opencode/`) or provider-qualified (`opencode/big-pickle`).

## Why the CLI backend is the default

Measured 2026-12-07: direct Zen HTTP calls from outside OpenCode on free
models are throttled hard (and third parties report flat `403` free-tier
refusals), while the same models answer keyless through the OpenCode CLI
with the much larger in-app quota. The bot therefore ships the pinned
OpenCode release binary in the `slack-bot` image and runs one loopback
`opencode serve` per container:

- `__main__` starts `opencode serve` on `OPENCODE_SERVER_URL` (loopback only,
  HTTP basic auth with a random per-boot password in the process
  environment) and waits for its `/global/health` liveness endpoint;
- every planner/answer call runs `opencode run --server … --agent mhab-chat
  --model … --format json --archived --auto` (~2–4 s overhead against the
  shared server; model latency dominates);
- the `mhab-chat` agent (`slack-bot/opencode/agents/mhab-chat.md`) replaces
  the system prompt and is *instructed* not to use tools, but keeps the
  tools and step budget that a real OpenCode session has — see the gate
  note below. The container is the sandbox: WORKDIR is an empty home and
  an accidental tool use costs seconds, never data.
- chat turns are serialized into `### SYSTEM` / `### USER` /
  `### ASSISTANT` sections because `opencode run` takes one prompt, not a
  message array;
- the bot's `/health` reports `model_backend` and `model_backend_ok`, so a
  dead serve child degrades the Compose healthcheck like a dead sidecar.

The free CLI quota is per OpenCode installation/workspace identity: the NUC's
fresh container state has its own allowance, and losing it (volume wipe)
costs nothing but re-authentication elsewhere — there is no key to rotate.

## Connection settings

| Setting | Value | Notes |
| --- | --- | --- |
| `MODEL_BACKEND` | `cli` | `cli` or `http` |
| `OPENCODE_SERVER_URL` | `http://127.0.0.1:4096` | Loopback serve child (Compose host allowed) |
| `OPENCODE_AGENT` | `mhab-chat` | No-tools agent shipped in the image |
| `OPENCODE_CLI_PATH` | `opencode` | Binary on `PATH` inside the image |
| `ZEN_BASE_URL` | `https://opencode.ai/zen/v1` | `http` backend only; do not append `/chat/completions` |
| `OPENCODE_API_KEY` | secret | Required only for `MODEL_BACKEND=http` |
| `ZEN_TIMEOUT_SECONDS` | `120` | Per call (also bounds each CLI subprocess) |
| `ZEN_MAX_RETRIES` | `5` | HTTP: 408, 429, 500–504; CLI: error events, non-zero exits, timeouts |
| `PLANNER_REASONING_EFFORT` | `none` | `http` backend only (free CLI models ignore it) |
| `ANSWER_REASONING_EFFORT` | `low` | `http` backend only |

The `http` backend sends non-streaming JSON with `temperature: 0`, capped
`max_tokens`, and `reasoning_effort` when non-empty. The `/v1/models` list is
informational; a free-model id rename only needs an env change and restart.

## Free-tier behavior

The free `*-free` models share a usage limit on either backend. The CLI
surfaces it as a `provider.free-limit` error event (mirroring the HTTP
backend's 429 `FreeUsageLimitError`); both paths retry with exponential
backoff plus jitter (base `ZEN_RETRY_BASE_SECONDS`, ceiling
`ZEN_RETRY_MAX_SECONDS`), log each retry, and after `ZEN_MAX_RETRIES` the bot
posts a friendly in-thread error naming the retry count — never a silent
non-reply. Failing closed this way is deliberate: the free tier's limits are
not an excuse to skip retrieval or fabricate.

## Verifying the connection

From the NUC (outbound 443 to `opencode.ai` must pass on either backend):

```bash
docker compose exec -T slack-bot opencode run --model opencode/big-pickle \
  --format json --archived --auto "Reply with exactly: pong" | tail -1
```

A JSON line containing `pong` proves the CLI path end to end. A successful
live check is still an answered @mention. On the `http` backend a 401 means
the key is absent or invalid; a connection error points at the DMZ egress
policy, not the bot.

## Data boundary

Prompts (thread history bounded by `MAX_HISTORY_TOKENS`) and the retrieved
evidence text leave the NUC toward `opencode.ai` on every answered question,
on both backends. Real Drive data is approved for the test phase; revisit at
production review. Model IDs, not the key, belong in the tracked example file.
