# MHAB-GPT documentation

This directory is the source of truth for operating and maintaining MHAB-GPT
in both its Windows prototype and Ubuntu server forms. Generated runtime state,
credentials, and backups are intentionally excluded from version control.

## Documentation map

| Document | Purpose |
| --- | --- |
| [Architecture](architecture.md) | Components, directory boundaries, configuration, and startup flow |
| [Configuration reference](configuration.md) | Complete runtime variables, defaults, paths, and ownership |
| [Drive sidecar API and CLI](api.md) | Authentication, endpoints, schemas, SSE, errors, and commands |
| [Development](development.md) | Environment setup, tests, CI, source responsibilities, and change rules |
| [Security](security.md) | Trust boundaries, secret inventory, rotation, audits, and incident response |
| [Operations](operations.md) | Prerequisites, startup, shutdown, health checks, and normal use |
| [Server deployment](deployment.md) | Ubuntu VM, Docker Compose, OAuth bootstrap, NPM, and production cutover |
| [GitHub and releases](github.md) | Repository creation, CI, GHCR images, staging, and promotion |
| [Maintenance](maintenance.md) | Backups, restores, upgrades, rollback, and cleanup |
| [Current handoff](handoff.md) | Deployment status, known limitations, and next actions |
| [Branding](branding.md) | Exact-name customization, license constraint, and implementation |
| [LiteLLM integration](integrations/litellm.md) | Connect MHAB-GPT to the `litellm.example.org` LiteLLM backend |
| [Google Drive search](integrations/google-drive-search.md) | Configure mandatory, live, read-only retrieval from the MHAB Drive folder |
| [Troubleshooting](troubleshooting.md) | Common failures and safe diagnostic commands |
| [Validation record](validation.md) | Repeatable test results and checks still requiring live Google authorization |
| [ADR-0001](decisions/0001-project-local-uv-runtime.md) | Why the installation uses a project-local `uv` runtime |
| [ADR-0002](decisions/0002-small-scale-branding.md) | Why and how exact MHAB-GPT branding is applied |
| [ADR-0003](decisions/0003-live-read-only-drive-retrieval.md) | Why Drive knowledge uses a live read-only sidecar rather than a local RAG index |
| [ADR-0004](decisions/0004-standards-first-integration.md) | Standards-first rule and the narrow exception for mandatory live Drive retrieval |
| [ADR-0005](decisions/0005-single-vm-container-deployment.md) | Why production uses an Ubuntu VM and Docker Compose |

## Documentation conventions

- Paths are relative to the repository root unless an absolute path is shown.
- `backend/` is generated and disposable except for `backend/shared/data/`.
- Commands are PowerShell for Windows and Bash for Ubuntu; each runbook labels
  its target environment.
- Update these documents whenever launcher behavior, the pinned release,
  persistence paths, network exposure, or branding changes.
- Never put a live value into documentation. Use placeholders and describe the
  private source of the value instead.
