# Current handoff

Last updated: 2026-12-07 (Australia/Sydney)

## Status

| Item | State |
| --- | --- |
| Windows prototype | Existing and previously live-validated |
| Linux portability changes | Windows and Ubuntu 24.04 CI tests pass |
| Dockerfiles and Compose | Both images build successfully in GitHub CI |
| GitHub CI and GHCR release workflows | Pushed; documentation/security snapshot passed CI run #7 |
| Git repository | Initialized on `main`; reviewed baseline commit created |
| GitHub repository | `Monash-High-Altitude-Balloon/mhabgpt` (public); clean-slate from OPSEC-audited `v0.2.3` on 2026-12-07 |
| Source completeness | Tracked source synchronized before documentation update; only generated/private state ignored |
| Security audit | Current tree and existing history contain no high-confidence credential patterns |
| Documentation | Architecture, configuration, API, development, security, deployment, operations, and maintenance covered |
| Ubuntu server VM | Provisioned 2026-12-06 (single VM, local image build) |
| NPM public route | Configured 2026-12-06 |
| Retrieval | Drive full-text candidates, parallel parsing and reasoning valves deployed 2026-12-06 |
| Release | `v0.2.3` (see `CHANGELOG.md`) |
| Naming | Portal `MHAB-SEARCH`, model/engine `MHAB-GPT vX.Y.Z` (see `branding.md`) |

## Current pinned versions

- Open WebUI: `v0.11.4`
- Python sidecar base: `python:3.11-slim-bookworm`
- Deployment model: one Open WebUI worker with SQLite on VM block storage

## Security invariants

- Google Drive remains the source of truth.
- OAuth scope is exactly `drive.readonly` and the root folder is fixed server-side.
- The metadata index contains no descriptions, bodies, chunks, or embeddings.
- Every MHAB-GPT request retrieves before generation and fails closed.
- The Drive sidecar port is never published.
- Runtime secrets, databases, logs, and backups remain outside Git.

## Next actions

1. Exercise backup restore on a scratch VM (backups exist; restore untested).
2. Build a larger representative question set and re-measure retrieval hits and
   latency after any retrieval or model change.
3. Move off-host encrypted backups into place.

## Known limitations

- This workstation does not currently have Docker or WSL. GitHub CI confirms
  both images build on Ubuntu 24.04; live Compose behavior still requires staging.
- Python 3.11 remains supported, but `google.api_core` warns that new releases
  will drop it after 2027-10-24. Validate and adopt Python 3.12 before then.
- The Open WebUI configurator imports upstream implementation modules. Every
  Open WebUI upgrade therefore needs a staging smoke test.
- Exact-name branding uses the upstream small-scale deployment exemption and
  must be rechecked if the rolling user count or licensing terms change.
- Modification time indicates recency, not organisational approval.
