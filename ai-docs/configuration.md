# Configuration reference

MHAB-GPT has two supported runtime modes. The Windows prototype uses the batch
launchers and private files beneath `backend/`. The Ubuntu deployment uses
Docker Compose and private files copied from the examples under `deploy/`.
Values shown in tracked example files are placeholders or non-secret defaults.

## Configuration ownership

| Concern | Windows prototype | Ubuntu server |
| --- | --- | --- |
| Open WebUI runtime | `start-open-webui.bat` | `deploy/.env` and `deploy/compose.yaml` |
| Drive settings | `backend/shared/secrets/drive-search/config.env` | `deploy/secrets/drive-search.env` |
| Google OAuth client | Path named by Drive settings | `deploy/secrets/google-oauth-client.json` |
| Google OAuth token | `backend/shared/secrets/drive-search/google-token.dpapi` | `drive-search-state` named volume |
| Open WebUI state | `backend/shared/data/` | `open-webui-data` named volume |
| Drive metadata | `backend/shared/cache/drive-search/metadata.sqlite3` | `drive-search-cache` named volume |

Do not copy a Windows DPAPI token to Linux. Authorize the server separately.

## Compose deployment variables

Copy `deploy/.env.example` to `deploy/.env`. The live file is ignored by Git
and must be mode `0600` on Linux.

| Variable | Required/default | Purpose |
| --- | --- | --- |
| `COMPOSE_PROJECT_NAME` | `mhabgpt` | Stable Compose project and volume prefix |
| `OPEN_WEBUI_VERSION` | `v0.11.4` | Exact upstream image used for a local build |
| `IMAGE_REGISTRY` | `ghcr.io` | Container registry |
| `IMAGE_NAMESPACE` | required | GitHub owner or organisation containing private images |
| `IMAGE_TAG` | `local` | Immutable release tag in production |
| `WEBUI_BIND_ADDRESS` | `127.0.0.1` | Host interface publishing Open WebUI |
| `WEBUI_HOST_PORT` | `3000` | Host port forwarded to container port 8080 |
| `WEBUI_URL` | required | Canonical external HTTPS URL |
| `CORS_ALLOW_ORIGIN` | required | Allowed browser origin; normally equal to `WEBUI_URL` |
| `WEBUI_SECRET_KEY` | required | Stable random session and valve-encryption key |
| `ENABLE_SIGNUP` | `false` in normal use | Temporary first-administrator bootstrap switch |
| `MHAB_BASE_MODEL_ID` | project default | Existing Open WebUI model connection wrapped by `MHAB-GPT` |

Changing `WEBUI_SECRET_KEY` can invalidate sessions and encrypted configuration.
Back it up with the application state and rotate it only as a planned incident
or migration operation.

## Drive sidecar variables

The prefix is `MHAB_DRIVE_`. Pydantic reads process environment first and then
the private configuration file. Compose supplies the container path overrides
directly and loads the remaining values from
`deploy/secrets/drive-search.env`.

| Variable | Default/constraint | Purpose |
| --- | --- | --- |
| `ROOT_FOLDER_ID` | project root ID | Fixed Drive folder and descendant scope |
| `CLIENT_SECRETS_PATH` | `google-oauth-client.json` | Desktop OAuth client JSON |
| `SERVICE_TOKEN` | required; at least 32 characters | Bearer credential between Open WebUI and the sidecar |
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

The root folder ID is server-owned. No HTTP request can override it. The
metadata database may contain IDs, names, paths, MIME types, timestamps, sizes,
links, and the Drive Changes cursor, but never descriptions, document bodies,
extracted text, passages, chunks, or embeddings.

## Open WebUI filter valves

`customizations/configure_drive_grounding.py` installs encrypted valves for the
mandatory filter and creates or updates the `MHAB-GPT` model preset. The
service URL is constrained to loopback HTTP or the Compose service name; the
service token comes from the same private Drive configuration. The filter
defaults to fail closed when retrieval fails.

The relevant configuration-time overrides are:

| Variable | Default | Purpose |
| --- | --- | --- |
| `DATA_DIR` | Open WebUI project data path | Database containing functions and model presets |
| `WEBUI_SECRET_KEY` / `WEBUI_SECRET_KEY_FILE` | runtime-specific | Valve encryption key source |
| `MHAB_DRIVE_CONFIG_PATH` | project-private config | Service-token source |
| `MHAB_DRIVE_FILTER_PATH` | tracked filter source | Filter installed into Open WebUI |
| `MHAB_DRIVE_SERVICE_URL` | `http://127.0.0.1:8091` | Approved sidecar endpoint |
| `MHAB_BASE_MODEL_ID` | project default | Model used beneath the preset |

Filter valves with code defaults (the configurator keeps these defaults
unless it sets the valve itself):

| Valve | Default | Purpose |
| --- | --- | --- |
| `planner_reasoning_effort` | `none` | Reasoning for the file-selection JSON call; empty uses the model default |
| `answer_reasoning_effort` | `low` | Reasoning for the grounded answer when the client sends none; empty uses the model default |

Stop Open WebUI before running the configurator directly because it modifies
the Open WebUI SQLite database.

## Generated cache variables

The Windows launcher redirects `UV_CACHE_DIR`, `UV_PYTHON_INSTALL_DIR`,
`HF_HOME`, `HF_HUB_CACHE`, `SENTENCE_TRANSFORMERS_HOME`, `TORCH_HOME`, and
`TIKTOKEN_CACHE_DIR` beneath ignored `backend/`. These locations are
reproducible and are not source or backup boundaries.

## Safe change procedure

1. Change the tracked example and this reference together.
2. Apply the corresponding private value outside Git.
3. Restart only the affected service.
4. Run the health and retrieval checks in `operations.md` or `deployment.md`.
5. Confirm `git status --ignored --short` still shows live secrets as ignored.
