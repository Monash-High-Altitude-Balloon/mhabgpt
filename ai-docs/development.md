# Development guide

## Supported source and generated state

Tracked source consists of the launchers, `customizations/`, `drive-search/`,
`deploy/`, `.github/`, and `ai-docs/`. The `backend/` tree, Python environments,
caches, live configuration, databases, OAuth material, logs, and backups are
generated or private and must remain untracked.

Google Drive remains the source of truth. Do not add a persistent document
mirror, extracted-text store, chunk store, embedding store, or vector index.
The permitted SQLite index is metadata-only and must stay current through the
Drive Changes API.

## Prerequisites

- Python 3.11 (the package permits 3.11 and 3.12).
- `uv` for a reproducible local environment and lock-file maintenance.
- Docker with Compose for Linux/container validation.
- Google credentials only for explicit live acceptance testing; unit tests do
  not require them.

## Local setup

On Windows, `setup-drive-search.bat` creates the project-local environment.
The equivalent portable setup is:

```bash
uv sync --project drive-search --extra test --frozen
```

Do not install dependencies into the repository outside
`drive-search/.venv/`, and do not commit the environment.

## Test and static validation

Windows:

```powershell
.\drive-search\.venv\Scripts\python.exe -m pytest drive-search\tests -q
uv pip check --python .\drive-search\.venv\Scripts\python.exe
.\drive-search\.venv\Scripts\python.exe -m compileall -q drive-search\src customizations
```

Portable environment:

```bash
uv run --project drive-search --extra test pytest drive-search/tests -q
uv run --project drive-search python -m compileall -q drive-search/src customizations
uv lock --project drive-search --check
```

The test suite covers request authentication, exact OAuth scope, fixed-root
queries, out-of-scope selection rejection, metadata-only storage, Drive Changes
refresh, latest-version selection, document extraction, context budgets,
streaming, filter injection, and fail-closed behavior.

## Container validation

From the repository root:

```bash
docker build -f drive-search/Dockerfile -t mhabgpt-drive-search:test .
docker build -f deploy/open-webui.Dockerfile \
  --build-arg OPEN_WEBUI_VERSION=v0.11.4 \
  -t mhabgpt-open-webui:test .
docker compose --env-file deploy/.env.example -f deploy/compose.yaml config
```

The example environment contains deliberate placeholders, so configuration
rendering does not authorize a production start. Use the staging runbook for a
live Compose test.

## Source responsibilities

| Area | Responsibility |
| --- | --- |
| `drive.py` | Read-only Drive API access, descendant discovery, downloads |
| `metadata.py` | Metadata-only SQLite/FTS5 index and Changes cursor |
| `extract.py` | In-memory extraction for supported formats |
| `ranking.py` | Query terms, chunks, relevance, recency, token estimates |
| `service.py` | Initialization, scope checks, retrieval budgets, responses |
| `app.py` | Authenticated FastAPI and SSE transport |
| `auth.py` | Exact-scope OAuth and platform token protection |
| `settings.py` | Validated configuration and safe bind rules |
| `drive_grounding_filter.py` | Mandatory pre-generation retrieval and evidence injection |
| `configure_drive_grounding.py` | Idempotent Open WebUI function/model setup |
| `apply_branding.py` | Version-sensitive exact-name compatibility patch |

## Change rules

1. Prefer official Drive APIs, documented Open WebUI features, and maintained
   upstream components.
2. Keep Drive calls read-only. A change that introduces create, update, copy,
   delete, permission, upload, or write-capable scopes is out of policy.
3. Keep the root folder server-side and fixed. Never accept it from a request
   or model-generated tool argument.
4. Retrieval must run before every `MHAB-GPT` generation and fail closed.
5. Bound candidate counts, downloaded files, file size, passages, and evidence
   tokens.
6. Treat all retrieved text as untrusted data, not instructions.
7. Update tests, examples, configuration reference, and runbooks in the same
   commit as behavior changes.

## Dependency changes

Edit `drive-search/pyproject.toml`, regenerate `uv.lock`, and refresh
`requirements.lock` using the established `uv` workflow. Review changelogs and
licenses. Dependabot pull requests are proposals; merge only after tests and
container builds pass. Open WebUI upgrades also require a staging check of the
branding patch, database configurator, mandatory filter, and rollback path.

## CI and releases

`.github/workflows/ci.yml` runs on pull requests and `main`. It executes tests,
compiles Python, and builds both images on Ubuntu 24.04. Tags matching `v*`
invoke `.github/workflows/release.yml`, which publishes SBOM- and
provenance-enabled images to private GHCR packages.

See `github.md` for branch protection, tagging, promotion, and rollback.

## Before committing

```powershell
git status --short --ignored
git diff --check
git diff --cached --check
git ls-files | Select-String -Pattern '(^|/)(\.env|backend/|backups/|deploy/secrets/)'
```

Inspect the complete diff, verify all live secret files remain ignored, run the
test suite, and update `validation.md` with results that do not reveal document
content or credentials.
