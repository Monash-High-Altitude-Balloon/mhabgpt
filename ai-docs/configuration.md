# Configuration reference

MHAB-GPT has two supported runtime modes. The Slack deployment uses Docker
Compose and private files copied from the examples under `deploy/`. The
Windows prototype runs the Drive sidecar only, through the batch launchers and
private files beneath `backend/`. Values shown in tracked example files are
placeholders or non-secret defaults.

## Configuration ownership

| Concern | Slack deployment (Compose) | Windows prototype (sidecar only) |
| --- | --- | --- |
| Image selection | `deploy/.env` (`IMAGE_*`) | batch launchers (local build) |
| Slack and model gateway settings | `deploy/secrets/slack-bot.env` | not applicable |
| Drive settings | `deploy/secrets/drive-search.env` | `backend/shared/secrets/drive-search/config.env` |
| Google OAuth client | `deploy/secrets/google-oauth-client.json` | path named by Drive settings |
| Google OAuth token | `drive-search-state` named volume | `backend/shared/secrets/drive-search/google-token.dpapi` |
| Drive metadata | `drive-search-cache` named volume | `backend/shared/cache/drive-search/metadata.sqlite3` |

Do not copy a Windows DPAPI token to Linux. Authorize the server separately.

## Compose deployment variables

Copy `deploy/.env.example` to `deploy/.env`. The live file is ignored by Git
and must be mode `0600` on Linux. The poll-merge auto-deployer overrides
`IMAGE_TAG` through the process environment and never rewrites this file.

| Variable | Required/default | Purpose |
| --- | --- | --- |
| `COMPOSE_PROJECT_NAME` | `mhabgpt` | Stable Compose project and volume prefix |
| `IMAGE_REGISTRY` | `ghcr.io` | Container registry |
| `IMAGE_NAMESPACE` | required | GitHub owner or organisation containing private images |
| `IMAGE_TAG` | `local` | Release tag in production; the poller exports `main-<shortsha>` |

## Slack bot variables

Copy `deploy/secrets/slack-bot.env.example` to `deploy/secrets/slack-bot.env`
(mode `0600`). All values are read from the environment; there is no config
file. The bot refuses to start with an empty Slack token, Drive service
token, `LLM_BASE_URL`, or `LLM_API_KEY`.

| Variable | Default/constraint | Purpose |
| --- | --- | --- |
| `SLACK_BOT_TOKEN` | required; `xoxb-` | Bot token (Socket Mode app) |
| `SLACK_APP_TOKEN` | required; `xapp-` | App-level token with `connections:write` |
| `LLM_BASE_URL` | required; https, ends in `/v1` | OpenAI-compatible chat-completions API base |
| `LLM_API_KEY` | required | Gateway key (Bearer); pre-paid, from the gateway owner |
| `SLACK_PLANNER_MODEL` | `qwen-flash-next` | Model for file selection |
| `SLACK_ANSWER_MODEL` | `qwen-flash-next` | Model for the grounded answer |
| `MHAB_DRIVE_SERVICE_URL` | `http://drive-search:8091`; loopback/Compose host | Sidecar endpoint (never a public host) |
| `MHAB_DRIVE_SERVICE_TOKEN` | required; matches the sidecar | Bearer credential to the sidecar |
| `MHAB_DRIVE_TIMEOUT_SECONDS` | `120`; 5-180 | Sidecar call timeout |
| `SLACK_ALLOWED_CHANNEL_IDS` | empty (test phase) | Comma-separated `C…` IDs; empty allows all |
| `SLACK_ALLOWED_USER_IDS` | empty (test phase) | Comma-separated `U…` DM allowlist; empty allows all |
| `SLACK_NON_ALLOWED_BEHAVIOR` | `silent` | `silent` or `reply` for non-allowlisted channels |
| `PLANNER_REASONING_EFFORT` | `none` | Reasoning for the file-selection call (`none`, `low`, `medium`, `xhigh`, or empty to omit) |
| `ANSWER_REASONING_EFFORT` | `low` | Reasoning for the grounded answer |
| `MAX_HISTORY_TOKENS` | `6000`; 1000-24000 | Thread-history budget (estimated tokens) |
| `CANDIDATE_LIMIT` | `50`; 10-100 | Metadata shortlist size |
| `MAX_SELECTED_FILES` | `5`; 1-10 | Maximum files the planner may select |
| `LLM_TIMEOUT_SECONDS` | `120`; 5-600 | Per gateway call |
| `LLM_MAX_RETRIES` | `5`; 0-12 | Retries for 408/429/5xx |
| `LLM_RETRY_BASE_SECONDS` | `2`; 0.1-60 | Exponential backoff base |
| `LLM_RETRY_MAX_SECONDS` | `90`; 1-600 | Backoff ceiling |
| `HEALTH_HOST` | `127.0.0.1` | Loopback health listener bind |
| `HEALTH_PORT` | `8092`; 1024-65535 | Loopback health listener port |

Model IDs are gateway-specific; a renamed model only needs an env edit and
restart, never a rebuild.

## Drive sidecar variables

The prefix is `MHAB_DRIVE_`. Pydantic reads process environment first and then
the private configuration file (Windows). Compose supplies the container path
overrides directly and loads the remaining values from
`deploy/secrets/drive-search.env`.

| Variable | Default/constraint | Purpose |
| --- | --- | --- |
| `ROOT_FOLDER_ID` | project root ID | Fixed Drive folder and descendant scope |
| `CLIENT_SECRETS_PATH` | `google-oauth-client.json` | Desktop OAuth client JSON |
| `SERVICE_TOKEN` | required; at least 32 characters | Bearer credential to the sidecar |
| `HOST` | `127.0.0.1` | Listener; `0.0.0.0` is allowed only with container mode |
| `CONTAINER_MODE` | `false` | Explicit guard for an all-interface container bind |
| `PORT` | `8091`; 1024-65535 | Sidecar port |
| `EVIDENCE_TOKEN_BUDGET` | `8000`; 1000-24000 | Maximum estimated evidence context |
| `METADATA_CANDIDATE_LIMIT` | `50`; 10-100 | Maximum metadata shortlist for planning |
| `MAX_DOCUMENTS` | `5`; 1-10 | Maximum downloaded documents per retrieval |
| `MAX_PASSAGES` | `8`; 1-20 | Maximum returned ranked passages |
| `MAX_FILE_BYTES` | 20 MiB; 1-100 MiB | Per-file download ceiling |
| `FOLDER_CACHE_TTL_SECONDS` | runtime default 60; 30-86400 | In-memory folder discovery cache |
| `SECRETS_DIRECTORY` | project-private path | Base for Windows/local secret files |
| `CONFIG_PATH` | `<secrets>/config.env` | Optional settings-file override |
| `TOKEN_PATH` | platform-specific private path | OAuth token location |
| `CACHE_DIRECTORY` | project cache path | Base for disposable metadata state |
| `METADATA_INDEX_PATH` | `<cache>/metadata.sqlite3` | Metadata-only SQLite/FTS5 index |

### Engine model gateway variables

The prefix is `MHAB_LLM_`, also loaded from `deploy/secrets/drive-search.env`.
They configure `POST /answer/stream`; without `BASE_URL` and `API_KEY` that
endpoint returns the `not_configured` error and retrieval endpoints still work.

| Variable | Default/constraint | Purpose |
| --- | --- | --- |
| `BASE_URL` | empty; ends in `/v1`; https, or http only for loopback, a private IP, or a single-label Compose service name | OpenAI-compatible chat-completions API base |
| `API_KEY` | empty; secret | Bearer key for the gateway (the engine holds the only copy after ADR-0009) |
| `PLANNER_MODEL` | `qwen-flash-next` | Model that selects files |
| `ANSWER_MODEL` | `qwen-flash-next` | Model that writes the answer |
| `PLANNER_REASONING_EFFORT` | `none` | `none`, `minimal`, `low`, `medium`, `high`, `xhigh`, or empty |
| `ANSWER_REASONING_EFFORT` | `low` | Same values |
| `MAX_ANSWER_TOKENS` | `1200`; 200-8000 | Answer length ceiling |
| `MAX_HISTORY_TOKENS` | `6000`; 1000-24000 | Conversation budget, newest turns first |
| `TIMEOUT_SECONDS` | `120`; 5-600 | Per-request gateway timeout |
| `MAX_RETRIES` | `5`; 0-12 | Retries for 408, 429 and 5xx |
| `RETRY_BASE_SECONDS` | `2`; 0.1-60 | Exponential backoff base (with jitter) |
| `RETRY_MAX_SECONDS` | `90`; 1-600 | Backoff ceiling |

The root folder ID is server-owned. No HTTP request can override it. The
metadata database may contain IDs, names, paths, MIME types, timestamps, sizes,
links, and the Drive Changes cursor, but never descriptions, document bodies,
extracted text, passages, chunks, or embeddings.

## Generated state

On the Slack host, the two named volumes above are the whole durable state;
the auto-deploy state (`deploy/.deploy-state`) and the `.deploy-paused`
sentinel live beside Compose and are gitignored. The Windows launcher
redirects `UV_CACHE_DIR`, `UV_PYTHON_INSTALL_DIR`, and the model caches
beneath ignored `backend/`; those locations are reproducible and are neither
source nor backup boundaries.

## Safe change procedure

1. Change the tracked example and this reference together.
2. Apply the corresponding private value outside Git.
3. Restart only the affected service.
4. Run the health and retrieval checks in `deployment.md`.
5. Confirm `git status --ignored --short` still shows live secrets as ignored.
