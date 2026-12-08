# Validation record

## 2026-12-07: Slack bot migration (`0.3.0`, branch `feature/slack-bot-deployment`)

Open WebUI and the Windows prototype were removed; the Slack bot, its ported
retrieval pipeline, and the poll-merge deploy tooling were added. Validation
on an Ubuntu workspace (no Docker available locally):

| Check | Result |
| --- | --- |
| Sidecar suite | 41 passed (`pytest drive-search/tests -q`) |
| Slack bot suite | 43 passed (`pytest slack-bot/tests -q`) — event filters, pipeline with fake sidecar/LLM gateway, fail-closed 5xx, planner JSON repair, 429/5xx backoff, history trimming, health endpoint, gateway client (OpenAI contract, retry/fail-fast, effort omission), markdown-block final answer |
| Contract pin | Bot tests validate fake payloads against `mhab_drive_search.schemas` |
| Runtime import isolation | Bot imports need no `mhab_drive_search` module (Compose contract is JSON) |
| Python compilation | Both packages compile (`compileall`) |
| Lock files | `uv.lock` + hash-locked `requirements.lock` generated for `slack-bot` |
| Compose YAML | Parses; renders with the example env placeholders |
| Shell scripts | `bash -n` clean (preflight, smoke, backup, restore, auto-deploy) |
| LLM gateway live probe | `POST https://api.weiweiwei.net/v1/chat/completions` with `qwen-flash-next` returns standard `chat.completion` JSON; transient upstream 500s (`litellm … Connection error`) observed and covered by the retry policy |

Not yet exercised (requires the NUC): headless Drive authorize re-verified
against `main` images, merge-deploy tick on the restored `main` checkout,
and backup/restore. These are the remaining acceptance items;
live Compose start, Socket Mode, mention round-trips with real Drive data,
and the markdown-block answer rendering were accepted on the NUC during
PR #3 testing (branch images).

## 2026-12-07: Public organisation repository port (`v0.2.3`)

The audited `v0.2.3` tree was ported as a clean-slate public repository under
`Monash-High-Altitude-Balloon/mhabgpt` (`main` branch, annotated tag `v0.2.3`).
Deployment identifiers (Drive root folder ID, gateway host names, model alias)
and test-fixture names were verified absent before publication. GitHub CI
(`secret-scan` with gitleaks `v8.30.1`, `sidecar-tests`, and
`container-builds`) and the `Publish release` workflow validate every push and
release tag.

## 2026-12-06: Pre-port private repository and documentation audit

Authenticated GitHub API inspection confirmed the initial private repository was
unarchived and used `main`. Before this documentation update, local `main` and
`origin/main` resolved to the same commit with no tracked or untracked source
change. Ignored content consisted of generated runtimes, environments, caches,
and private runtime state.

The tracked tree and all five existing commits were checked for high-confidence
private-key, AWS, GitHub, Google API key, Slack token, and JWT patterns; no
matches were found. No sensitive live filename was tracked. Local runtime
credentials were confirmed present only beneath ignored paths. Git and Docker
exclusions were then expanded for databases, WebUI secret keys, additional
credential JSON names, and PKCS#12 key containers.

Documentation now covers architecture, complete configuration, the Drive API
and CLI, development, security, operations, deployment, maintenance, GitHub,
troubleshooting, and handoff. Post-change validation passed:

| Check | Result |
| --- | --- |
| Unit and mocked integration suite | 36 passed, 1 POSIX-only test skipped on Windows |
| Dependency integrity | All 55 installed packages compatible |
| Python compilation | Sidecar and customizations compiled successfully |
| Lock file | `uv lock --check` passed |
| Patch whitespace | `git diff --check` passed |
| Local Markdown links | All relative targets resolved |
| `detect-secrets` scan | 72 tracked files scanned; 3 false positives reviewed |
| GitHub CI run #7 | Sidecar tests and both container builds passed |

The scanner findings were the example OAuth-client path, the fixed Drive folder
ID (metadata, not a credential), and deliberately invalid basic-auth syntax in
a URL-validation test. None grants access or contains a live value.

GitHub CI run #7 subsequently passed for commit `68e9a85`: the
`sidecar-tests` and `container-builds` jobs both completed successfully on the
pinned Ubuntu 24.04 runners.

Python 3.11.15 emitted the expected upstream notice that new
`google.api_core` releases will stop supporting Python 3.11 after 2027-10-24.
The current project remains supported; a staged Python 3.12 upgrade should be
completed before that date.

## 2026-10-21: Portable deployment implementation

The repository was extended with cross-platform token storage, configurable
runtime paths, a constrained Compose service URL, two Dockerfiles, Compose,
GitHub CI/GHCR workflows, deployment scripts, and operator runbooks.

Post-change local results: 36 tests passed and one POSIX-only permissions test
was skipped on Windows; Python compilation, dependency integrity, YAML syntax,
the uv lock check, and the credential-pattern scan passed. This workstation has
neither Docker nor WSL, so local container runtime validation was unavailable.

GitHub CI run #4 subsequently passed on pinned Ubuntu 24.04: the sidecar test
job and both container image builds completed successfully. Live service
startup, OAuth, NPM streaming, backup, and restore remain staging acceptance
checks rather than CI checks.

## 2026-10-01: Google Drive retrieval implementation

The implementation was validated locally on Windows with Python 3.11.15 and
then exercised against the authorized live Drive. Validation output retained
only counts and metadata completeness; it did not print document text or
credentials.

### Passed checks

| Area | Result |
| --- | --- |
| Unit and mocked integration suite | 30 tests passed |
| Dependency integrity | All 55 installed packages compatible |
| Python compilation | Sidecar and Open WebUI filter compiled successfully |
| Sidecar launcher | Started and stopped normally |
| Network binding | Listener restricted to `127.0.0.1:8091` |
| Unauthenticated retrieval | Rejected with HTTP `401` |
| Authorized request before Google OAuth | Failed safely with HTTP `503` |
| OAuth scope validation | Exact `drive.readonly` accepted; extra `drive.file` rejected |
| OAuth token storage | Windows DPAPI encryption round-trip passed |
| Fixed-folder scope | Mock Drive queries included only the root and discovered descendants |
| Version handling | Newest apparent version selected by `modifiedTime` |
| Context limits | Evidence stayed within configured token and passage budgets |
| Document extraction | DOCX, XLSX, PPTX, and plain-text paths passed |
| Open WebUI filter | Fresh evidence injected and prior evidence removed |
| Installed Open WebUI 0.11.4 runtime | Filter imported successfully with fail-closed enabled |
| Failure behavior | Filter stopped the request when the sidecar was unavailable |
| Write-surface check | No Drive create, update, copy, or delete call exists in the adapter |
| OAuth authorization | Personal account accepted with exact `drive.readonly` scope |
| Fixed live root | Verified as `MHAB Team Folder` |
| Recursive folder discovery | 1,177 accessible folders enumerated as metadata only |
| Live authenticated retrieval | 3 sources returned for the validation query |
| Live source fields | Every result contained title, modification time, and Drive URL |
| Cold live retrieval timing | 52.07 seconds while recursively refreshing 1,177-folder scope |
| Sidecar health after retrieval | `ready`, `authorized=true`, `root_verified=true` |
| Open WebUI function | Active filter, non-global, encrypted valves successfully decrypted at runtime |
| Filter execution | Live evidence marker injected with 3 complete sources |
| Model routing | Default/pinned `mhab-gpt` preset attached to mandatory filter over the configured base model |
| Combined launcher | Visible console started sidecar on 8091 and Open WebUI on 8080 |
| Person/contact regression | Generic request words were removed; precision-first field query returned evidence containing the requested name |
| Missing-value behavior | No phone-like value was present near the requested name, so retrieval correctly did not invent one |
| Query progress | SSE reports folder discovery, Drive-index searches/candidates, then current filename and parsed/total counts before completion |
| Metadata storage boundary | SQLite schema contains metadata only; no document body or extracted-text column |
| Hierarchical selection | Candidate shortlist and selected-file retrieval paths passed mocked integration tests |
| Scope validation | Fabricated/outside-root selected IDs are rejected before download |
| Planner JSON handling | Fenced structured JSON is accepted and selected IDs remain bounded |
| Drive Changes behavior | Mocked change updated metadata and advanced the saved page token |
| Deterministic freshness guard | An older selected ID was replaced by the newest same-folder apparent version |
| Bounded second round | Empty first evidence set triggered exactly one alternate selected-file round |
| Live metadata inventory | 3,223 files and 1,177 folders indexed; metadata storage about 3.4 MiB including WAL |
| Live selected-file validation | Invented ID rejected with HTTP 400; validated file returned one source in 2.11 seconds |
| Live Open WebUI hierarchical flow | UI showed 50 candidates reviewed, parsed 5 selected files, and completed with 5 current sources and a Drive citation |
| Post-restart incremental refresh | 3,226 files / 1,177 folders; 50-candidate shortlist returned in 1.43 seconds |
| Upstream stall bound | Official Drive client transport configured with a 30-second HTTP timeout |

Run the repeatable suite with:

```powershell
.\drive-search\.venv\Scripts\python.exe -m pytest drive-search\tests -q
uv pip check --python .\drive-search\.venv\Scripts\python.exe
```

### Still requiring user acceptance

- Answer quality for representative MHAB questions through the chat UI and the
  configured `litellm.example.org` model.
- Business-specific current-versus-obsolete decisions where modification time
  alone does not encode approval status.
- Each supported export format and download-restriction case against selected
  real files.

The filter is already attached and fail-closed. These are acceptance and
content-quality checks, not missing security or routing configuration.
