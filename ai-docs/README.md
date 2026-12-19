# MHAB-GPT documentation

This directory is the source of truth for operating and maintaining MHAB-GPT:
a Slack bot with mandatory, live, read-only Google Drive retrieval, deployed
on the outbound-only MHAB NUC. Generated runtime state, credentials, and
backups are intentionally excluded from version control. The project targets
Ubuntu only.

Before changing anything, read the repository [`AGENTS.md`](../AGENTS.md):
it defines the branches, the environments, who owns which path, and the
exact commands for contributing and promoting to production.

## Documentation map

| Document | Purpose |
| --- | --- |
| [Architecture](architecture.md) | Components, outbound-only topology, retrieval pipeline, and boundaries |
| [Configuration reference](configuration.md) | Complete runtime variables, defaults, paths, and ownership |
| [Drive sidecar API and CLI](api.md) | Authentication, endpoints, schemas, SSE, errors, and commands |
| [Development](development.md) | Environment setup, tests, CI, source responsibilities, and change rules |
| [Security](security.md) | Trust boundaries, secret inventory, rotation, audits, and incident response |
| [Operations](operations.md) | Start/stop, health checks, logs, normal use, and maintenance windows |
| [Server deployment](deployment.md) | NUC DMZ hosting, one-time provisioning, and the merge-deploy runbook |
| [GitHub and releases](github.md) | Branches, CI, GHCR images, releases, and protection |
| [Maintenance](maintenance.md) | Backups, restores, dependency updates, rollback, and cleanup |
| [Current handoff](handoff.md) | Deployment status, known limitations, and next actions |
| [Branding](branding.md) | Naming identity and the retired WebUI branding history |
| [LLM gateway integration](integrations/llm-gateway.md) | OpenAI-compatible chat-completions gateway, retries, and data boundary |
| [Google Drive search](integrations/google-drive-search.md) | Configure mandatory, live, read-only retrieval from the MHAB Drive folder |
| [Troubleshooting](troubleshooting.md) | Common failures and safe diagnostic commands |
| [Validation record](validation.md) | Repeatable test results and checks still requiring live acceptance |
| [ADR-0001](decisions/0001-project-local-uv-runtime.md) | Why the (removed) Windows installation used a project-local `uv` runtime |
| [ADR-0002](decisions/0002-small-scale-branding.md) | Why and how exact MHAB-GPT branding was applied (historical) |
| [ADR-0003](decisions/0003-live-read-only-drive-retrieval.md) | Why Drive knowledge uses a live read-only sidecar rather than a local RAG index |
| [ADR-0004](decisions/0004-standards-first-integration.md) | Standards-first rule and the narrow exceptions for mandatory retrieval and outbound-only glue |
| [ADR-0005](decisions/0005-single-vm-container-deployment.md) | Why deployment uses Ubuntu and Docker Compose (amended for the DMZ NUC) |
| [ADR-0006](decisions/0006-slack-bot-frontend-supersedes-open-webui.md) | Why the Slack bot replaced Open WebUI and LiteLLM |
| [ADR-0008](decisions/0008-dev-branch-and-environments.md) | `dev` branch, development environment, and promotion to production (branch model superseded by ADR-0012) |
| [ADR-0009](decisions/0009-engine-owns-the-answer-pipeline.md) | The engine owns the answer pipeline; the Slack bot is an adapter |
| [ADR-0010](decisions/0010-slack-channel-context-with-bot-token.md) | Recent Slack channel context is read with the bot token, and is background rather than evidence |
| [ADR-0011](decisions/0011-slack-math-as-images.md) | Why answer math renders as uploaded PNG images in Slack (Slack shows no LaTeX) |
| [ADR-0012](decisions/0012-single-production-branch.md) | One production branch: `dev` is retired and every merge to `main` deploys |
| [ADR-0013](decisions/0013-slack-message-search.md) | Slack message search is answer background alongside Drive, never a citable source |

## Documentation conventions

- Paths are relative to the repository root unless an absolute path is shown.
- Commands are Bash for Ubuntu (the only supported deployment platform).
- Update these documents whenever bot behavior, the pinned images,
  persistence paths, or network exposure change.
- Never put a live value into documentation. Use placeholders and describe the
  private source of the value instead.
