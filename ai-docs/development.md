# Development guide

## Supported source and generated state

Tracked source consists of `slack-bot/`, `drive-search/`, `deploy/`,
`.github/`, and `ai-docs/`. Python environments, caches, live configuration,
databases, OAuth material, logs, and backups are generated or private and
must remain untracked. The project targets Ubuntu (24.04 for the deployment
host); there is no Windows-specific code path.

Google Drive remains the source of truth. Do not add a persistent document
mirror, extracted-text store, chunk store, embedding store, or vector index.
The permitted SQLite index is metadata-only and must stay current through the
Drive Changes API.

## Prerequisites

- Ubuntu with Python 3.11 (both packages permit 3.11 and 3.12).
- `uv` for a reproducible local environment and lock-file maintenance.
- Docker with Compose for container and Compose validation.
- Google credentials only for explicit live acceptance testing; unit tests do
  not require them (the bot tests use an in-memory fake sidecar and a fake
  LLM gateway; `test_llm.py` runs the real client against an
  `httpx.MockTransport`).

## Local setup

From the repository root:

```bash
uv sync --project drive-search --extra test --frozen
uv sync --project slack-bot --extra test --frozen
```

Do not install dependencies outside each package's `.venv/`, and do not
commit the environments. The Slack bot tests import `mhab_drive_search`
(only `schemas.py`, which needs just pydantic) to pin the sidecar's request
and response contract; `pyproject.toml` maps the sidecar's `src/` onto the
test path for this.

## Test and static validation

```bash
uv run --project drive-search --extra test pytest drive-search/tests -q
uv run --project slack-bot --extra test pytest slack-bot/tests -q
uv run --project drive-search python -m compileall -q drive-search/src
uv run --project slack-bot python -m compileall -q slack-bot/src
uv lock --project drive-search --check
uv lock --project slack-bot --check
```

The sidecar suite covers request authentication, exact OAuth scope,
fixed-root queries, out-of-scope selection rejection, metadata-only storage,
Drive Changes refresh, latest-version selection, document extraction, context
budgets, and streaming. The bot suite covers event filtering and allowlists,
the pipeline happy path against a fake sidecar and fake LLM gateway, fail-closed on
sidecar failure, planner JSON repair and ID validation, query expansion, the
bounded follow-up round, 429 retry/backoff, thread-history trimming, status
message behavior, and the health endpoint.

## Container validation

From the repository root:

```bash
docker build -f drive-search/Dockerfile -t mhabgpt-drive-search:test .
docker build -f slack-bot/Dockerfile -t mhabgpt-slack-bot:test .
docker compose --env-file deploy/.env.example -f deploy/compose.yaml config
```

The example environment contains deliberate placeholders, so configuration
rendering does not authorize a production start. Use the deployment runbook
for a live Compose test.

## Source responsibilities

| Area | Responsibility |
| --- | --- |
| `drive.py` | Read-only Drive API access, descendant discovery, downloads |
| `metadata.py` | Metadata-only SQLite/FTS5 index and Changes cursor |
| `extract.py` | In-memory extraction for supported formats |
| `ranking.py` | Query terms, chunks, relevance, recency, token estimates |
| `service.py` | Initialization, scope checks, retrieval budgets, responses |
| `app.py` | Authenticated FastAPI and SSE transport |
| `answer.py` | Answer pipeline behind `/answer/stream`: planner, retrieval rounds, answer call, gateway client |
| `schemas.py` | The engine contract (both developers review changes) |
| `auth.py` | Exact-scope OAuth and mode-0600 token storage |
| `settings.py` | Validated configuration and safe bind rules |
| `bot.py` (bot) | Event filtering, thread locks, status edits, replies |
| `pipeline.py` (bot) | Previous copy of the pipeline; removed when the bot switches to `/answer/stream` (ADR-0009) |
| `llm.py` (bot) | OpenAI-compatible gateway client with 429/5xx backoff (`LLM_BASE_URL`) |
| `health.py` (bot) | Loopback health endpoint for the healthcheck |
| `__main__.py` (bot) | Socket Mode wiring and lifecycle |
| `auto-deploy.sh` | Poll-merge deploy, health wait, rollback |

## Change rules

1. Prefer official Drive APIs, documented Slack/OpenAI-compatible behavior,
   and maintained upstream components.
2. Keep Drive calls read-only. A change that introduces create, update, copy,
   delete, permission, upload, or write-capable scopes is out of policy.
3. Keep the root folder server-side and fixed. Never accept it from a request
   or model-generated tool argument.
4. Retrieval must run before every generated answer and fail closed.
5. Bound candidate counts, downloaded files, file size, passages, history,
   and evidence tokens.
6. Treat all retrieved text as untrusted data, not instructions.
7. Never answer from model memory when the sidecar failed; a visible error
   is correct behavior.
8. Update tests, examples, configuration reference, and runbooks in the same
   commit as behavior changes.

## Dependency changes

Edit the package's `pyproject.toml`, regenerate its `uv.lock`, and refresh
its `requirements.lock` using the established `uv` workflow (the Dockerfiles
install with `--require-hashes`):

```bash
uv lock --project slack-bot
uv export --project slack-bot --frozen --no-dev --no-emit-project \
  --output-file slack-bot/requirements.lock
```

Review changelogs and licenses. Dependabot pull requests are proposals;
merge only after tests and container builds pass.

## CI and releases

`.github/workflows/ci.yml` runs on pull requests and pushes to `main` and
`dev`: secret scan,
sidecar tests, Slack bot tests, and both image builds. Tags matching `v*`
invoke `.github/workflows/release.yml` (SBOM- and provenance-enabled images
plus a GitHub release). Every merge to `main` invokes
`.github/workflows/publish-main.yml`, which publishes `:main` and
`:main-<shortsha>` for the poll-merge deploy.

Work starts from `origin/dev`, never from `main`; see `AGENTS.md` for the
exact branch commands and `github.md` for promotion, protection, tagging and
rollback.

## Before committing

```bash
git status --short --ignored
git diff --check
git diff --cached --check
git ls-files | grep -E '(^|/)(\.env|deploy/secrets/|backups/)'
```

Inspect the complete diff, verify all live secret files remain ignored, run
both test suites, and update `validation.md` with results that do not reveal
document content or credentials.
