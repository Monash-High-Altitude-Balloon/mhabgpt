# MHAB-GPT

Source repository: <https://github.com/Monash-High-Altitude-Balloon/mhabgpt>

`main` is the default branch. Runtime credentials, deployment identifiers and
generated state are never committed.

MHAB-GPT is a branded Open WebUI deployment with mandatory, live, read-only
retrieval from a fixed Google Drive folder. Users reach it through the
**MHAB-SEARCH** access portal (the frontend name) and ask the **MHAB-GPT**
model (the engine); see [Branding](ai-docs/branding.md#desired-identity). It stores a small metadata-only
index but no persistent document mirror, chunks, embeddings, or vector index.

Two supported operating modes share the same source:

- **Windows prototype:** the existing batch launchers install and run the
  pinned release locally on loopback.
- **Ubuntu server:** Docker Compose runs Open WebUI and the Drive sidecar behind
  an existing Nginx Proxy Manager instance.

## Windows prototype

1. Run `start-open-webui.bat`.
2. Open <http://127.0.0.1:8080>.
3. Select **MHAB-GPT**.

See [Windows operations](ai-docs/operations.md) and the
[Google Drive integration](ai-docs/integrations/google-drive-search.md).

## Ubuntu server

The production stack is defined in `deploy/compose.yaml`. Copy only the example
configuration files, supply private values outside Git, and follow the
[server deployment runbook](ai-docs/deployment.md). Normal releases are built
by GitHub Actions and published as immutable GHCR images.

The current version is in [`VERSION`](VERSION) and shown in the model list as
`MHAB-GPT vX.Y.Z`; release notes are in [`CHANGELOG.md`](CHANGELOG.md) and on
the repository's GitHub releases.

Start here:

- [Documentation index](ai-docs/README.md)
- [Architecture](ai-docs/architecture.md)
- [Configuration reference](ai-docs/configuration.md)
- [Drive sidecar API and CLI](ai-docs/api.md)
- [Development guide](ai-docs/development.md)
- [Security and secret handling](ai-docs/security.md)
- [Server deployment](ai-docs/deployment.md)
- [GitHub setup and releases](ai-docs/github.md)
- [Maintenance and rollback](ai-docs/maintenance.md)
- [Current handoff](ai-docs/handoff.md)

Never commit `.env`, OAuth client JSON, refresh tokens, application databases,
chat data, backups, certificates, or private keys.
