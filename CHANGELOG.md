# Changelog

All notable changes are recorded here. Versions follow
[Semantic Versioning](https://semver.org/); the single source of the current
version is the root `VERSION` file. Each release tag `vX.Y.Z` must match
`VERSION` and have a section below, which becomes the GitHub release notes.

## [Unreleased]

### Added

- Slack message search as answer background (ADR-0013): the bot runs the
  question through Slack's Real-time Search API (`assistant.search.context`,
  bot token plus the asking event's `action_token`, since the legacy
  `search.messages` is user-token only) and sends the hits to
  `POST /answer/stream` as the optional `search` array. The engine renders them
  under a `SLACK_SEARCH_RESULTS` header inside `MHAB_LLM_SEARCH_TOKEN_BUDGET`
  (default 1200), for both the retrieval planner and the answer call: an answer
  can now cite Drive **and** mention relevant older Slack discussion with its
  channel and author, while `sources[]` stays Drive-only. The bot's own
  messages and the asking conversation are excluded and search failures fail
  open. Needs the `search:read.public` bot scope (app reinstall), so bot
  settings `SLACK_SEARCH_ENABLED` (default off) and `SLACK_SEARCH_LIMIT` (10)
  keep it dark until granted.
- Recent Slack channel context (ADR-0010): the bot reads the channel's recent
  messages with its own bot token (its own replies excluded) and sends them as
  the optional `context` array on `POST /answer/stream`. The engine renders them
  as one untrusted background message, capped by
  `MHAB_LLM_CONTEXT_TOKEN_BUDGET` (default 1200), for both the retrieval planner
  and the answer call, so a follow-up like "And the one before?" retrieves on the
  conversation instead of the bare message. Drive stays the only citable source;
  context failures fail open. Bot settings `SLACK_CONTEXT_ENABLED` (default
  off), `SLACK_CONTEXT_LIMIT` (20) and `SLACK_CONTEXT_MAX_AGE_MINUTES` (180).
- Slack math rendering: Slack shows no LaTeX anywhere (not even in Block Kit
  `markdown` blocks), so answers with `$…$`/`$$…$$` appeared as raw TeX. The
  bot now extracts the math from the answer's Markdown: display math renders
  to a small transparent PNG (matplotlib's built-in mathtext — no system TeX
  install) uploaded as a private Slack file and shown as an `image` block
  between the markdown blocks; inline math converts to Unicode text
  (`10^{-3}` → `10⁻³`, `1.8°/step`) so paragraphs stay intact. Any parse,
  render or upload failure degrades that answer to the Unicode form instead
  of failing it. New bot setting `SLACK_MATH_IMAGES` (default `true`;
  `false` skips images entirely). The Slack app needs the `files:write` bot
  scope for the uploads.
- Engine `POST /answer/stream` (ADR-0009): the full grounded-answer pipeline
  (shortlist, planner, selected retrieval with one follow-up round, answer
  call) as Server-Sent Events with `progress` snapshots at least every 10 s,
  one `answer` (Markdown, sources, notices) or one `error` with a stable
  `code`. Configured with `MHAB_LLM_*`; disabled until set. The contract is
  in `schemas.py`. `/health` also reports `version` and `answer_configured`.
  `httpx` is now a runtime dependency of the engine.

### Changed

- Single production branch (ADR-0012): `dev` is retired, so a pull request into
  `main` is the change and its merge is what the NUC deploys (by hand there
  today; the poll timer is optional per host). Dependabot targets `main`, CI
  push builds run on `main` only, and an optional second environment is a host
  (for example R720 VM 85) rather than a branch.
- The Slack bot calls the engine's `POST /answer/stream` (ADR-0009 steps 2
  and 3): `pipeline.py`, `llm.py` and the bot's `LLM_*`, model, reasoning and
  budget settings are removed (old lines are ignored); the engine holds the
  only gateway key. New bot setting `ENGINE_TIMEOUT_SECONDS` (default 300).
  Engine error codes map to the existing notices, plus a fail-closed
  `engine_unreachable` notice. Bot health requires engine `ready` and
  `answer_configured`. Preflight requires `MHAB_LLM_BASE_URL`/`API_KEY`; the
  smoke test checks `answer_configured` and runs the gateway probe from the
  engine container. Public docs no longer name the NUC's network or the
  gateway host.
- Development workflow: `dev` is the integration branch deployed to a
  development host, `main` stays production; promotion is a reviewed
  `dev` → `main` pull request merged with a merge commit (ADR-0008).
  CI also runs on `dev`, Dependabot targets `dev`, and `.github/CODEOWNERS`
  assigns the engine and the Slack bot to their developers.
- ADR-0009: the engine will own the answer pipeline behind
  `POST /answer/stream`, and the Slack bot becomes an adapter.
- `AGENTS.md` and `ai-docs/` describe the workflow with exact commands, and
  stale Windows-prototype and OpenCode Zen references were removed.

### Fixed

- `deploy/scripts/smoke-test.sh` now accepts a **degraded** Slack bot, which is
  what its own assertion already said. The bot answers `HTTP 503` whenever it is
  not fully healthy — its `health_ok()` probe requires the engine to report
  `ready`, so an unverified Drive root is enough — and `urlopen` raises on that
  status, so the check aborted before reaching the assertion. Because
  `auto-deploy.sh` rolls back on a failed smoke test, a good release was being
  rejected over an external Drive permission.

## [0.3.0] - 2026-12-07

### Added

- `slack-bot/`: a Slack front end for MHAB-GPT. It ports the mandatory
  Drive retrieval pipeline from the retired Open WebUI filter (shortlist,
  planner file selection, evidence retrieval, fail-closed behavior) and posts
  answers in-thread, editing one status message through the sidecar's SSE
  progress phases. Slack Socket Mode keeps the NUC outbound-only.
- Model calls go to a raw **OpenAI-compatible chat-completions gateway**
  (`LLM_BASE_URL` + `LLM_API_KEY`, standard `chat.completion` JSON, no SDK):
  for the test phase, the team's self-hosted endpoint with a pre-paid key and
  `qwen-flash-next` in both model slots (planner `reasoning_effort=none`,
  answers `low`), until a NUC-resident local LLM replaces it. Any
  OpenAI-compatible base URL works. Calls retry 408/429/5xx with exponential
  backoff plus jitter and fail closed with a friendly in-thread error.
- Answers post as a Slack
  `markdown` block, so the model's Markdown (`**bold**`, `[title](url)`
  citations, lists, tables) renders natively instead of showing raw syntax;
  the plain text remains the notification/search fallback.
- A loopback `/health` endpoint (Socket Mode, sidecar, and
  last-answer status) for the Compose healthcheck.
- `deploy/secrets/slack-bot.env.example` and a Compose `slack-bot` service.
- `:main` and immutable `:main-<shortsha>` images published on every merge to
  `main` by `.github/workflows/publish-main.yml`; a `slack-bot-tests` CI job.
- `deploy/scripts/auto-deploy.sh` with `mhabgpt-deploy.{service,timer}`
  systemd units: a poll-merge auto-deploy for the outbound-only DMZ host,
  with a `.deploy-paused` sentinel and rollback to the last-good images.

### Changed

- Open WebUI is fully retired (service, branding patch, configurator,
  mandatory filter file, `open-webui` image, `open-webui-data` volume,
  published port, and Nginx Proxy Manager): the Slack bot is the front end.
  `deploy/.env` no longer needs the WebUI variables.
- The answer backend moved from the self-hosted LiteLLM proxy container to a
  direct OpenAI-compatible chat-completions API (for now the team's
  self-hosted gateway endpoint); the LiteLLM proxy container is sunset for
  this deployment.

### Removed

- `customizations/` (branding, configurator, and the filter file; the filter
  logic lives in the bot), `deploy/open-webui.Dockerfile`, and
  `start-open-webui.bat`.
- The Windows prototype entirely: `setup-drive-search.bat`,
  `authorize-drive-search.bat`, `start-drive-search.bat`, and the DPAPI token
  code path. The project now targets Ubuntu only, and the Drive bot has no
  Windows behavior to test or document.

## [0.2.4] - 2026-12-07

### Performance

- Download files up to `max_file_bytes` (default 20 MiB) in a single HTTP
  request instead of serial 1 MiB chunks, sharply cutting large PDF transfer
  time while preserving the streaming byte ceiling.
- Extract PDFs with `pypdfium2` (PDFium, GIL-releasing) and keep `pypdf` as an
  automatic fallback; include `Page N` markers for page-level citations.
- Deduplicate back-to-back Google Drive Changes API syncs within a short
  10-second freshness window so `/candidates` and `/retrieve/selected` do not
  sync twice in the same question.
- Remember `(file_id, modifiedTime)` keys that hit `exportSizeLimitExceeded`
  in memory so repeat reads skip the failing export call and go straight to
  the Sheets API / plain-text fallback.

### Improved

- Preserve `Sheet: <name>` and pipe-delimited header rows across chunks of
  long spreadsheets.
- Extract PowerPoint tables (`shape.has_table`) and slide speaker notes in
  addition to shape text.
- Improve passage ranking with lightweight suffix normalization, part-number
  prefix matching, and exact multi-word phrase boosts.
- Bound parallel document fetches with a per-round deadline (45 s) so one
  stalled download emits a notice without blocking already-parsed files.
- Report the package/repository `VERSION` on the FastAPI app instead of a
  hardcoded `0.1.0`, and set `PYTHONPATH=/app/backend` on the Compose
  `configure` service.

## [0.2.3] - 2026-12-07

### Security

- Removed deployment identifiers from the code and documentation: the Drive
  root folder ID is now required configuration (no built-in default), the
  base model comes from `MHAB_BASE_MODEL_ID` or the private config (an
  existing preset keeps its base when unset), and gateway host names are
  placeholders.
- Test fixtures use invented names only.
- CI scans the full Git history for secrets with gitleaks.
- `SECURITY.md` points to GitHub private vulnerability reporting.

## [0.2.2] - 2026-12-07

### Fixed

- Google Docs, Sheets and Slides are no longer rejected because Drive's stored
  size (which includes embedded images) exceeds the download limit; the limit
  now applies to the exported content.
- Spreadsheets above Google's export limit are read tab by tab through the
  Google Sheets API (first tab via CSV, with a notice, if the API is
  unavailable); large presentations fall back to plain-text export.

### Changed

- Google Cloud setup now also enables the Google Sheets API (same
  `drive.readonly` scope).

## [0.2.1] - 2026-12-07

### Changed

- The access portal (Open WebUI frontend) is named `MHAB-SEARCH`; the
  Drive-grounded model and engine remain `MHAB-GPT vX.Y.Z`. The naming rule is
  documented in `ai-docs/branding.md`.

## [0.2.0] - 2026-12-07

### Added

- Google Drive full-text candidates: content inside Docs, Sheets, Slides, PDFs
  and Office files (people, part numbers, terms) is now found even when file
  names do not match. Hits outside the fixed root are discarded; nothing is
  stored locally.
- Parallel download and extraction of selected files, with a bounded
  in-memory parsed-text cache keyed by file ID and modification time.
- Filter valves `planner_reasoning_effort` (default `none`) and
  `answer_reasoning_effort` (default `low`).
- Release versioning: root `VERSION`, this changelog, the preset name
  `MHAB-GPT vX.Y.Z`, and GitHub releases created from tags.

### Changed

- The `MHAB-GPT` preset is described as "Search engine for MHAB Database".
- Open WebUI's generic suggested prompts are hidden.

### Fixed

- The file-selection call no longer exhausts its output budget on reasoning,
  which had truncated its JSON and forced the fallback order.
- Drive API clients are per thread; concurrent requests no longer share one
  non-thread-safe HTTP connection.

## [0.1.0] - 2026-10-21

### Added

- Initial Windows prototype and portable Ubuntu Docker Compose deployment:
  branded Open WebUI with mandatory, read-only, live Google Drive retrieval
  through the Drive sidecar, metadata-only index and GHCR release workflow.
