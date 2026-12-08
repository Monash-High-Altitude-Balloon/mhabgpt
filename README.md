# MHAB-GPT

Source repository: <https://github.com/Monash-High-Altitude-Balloon/mhabgpt>

`main` is the default branch. Runtime credentials, deployment identifiers and
generated state are never committed.

MHAB-GPT is a Slack bot with mandatory, live, read-only retrieval from a fixed
Google Drive folder. Mentions and DMs are answered only after the Drive
sidecar has retrieved current evidence; retrieval failure fails closed with a
visible in-thread error. Open WebUI (the earlier branded-UI front end) was
fully retired in `0.3.0` (see
[ADR-0006](ai-docs/decisions/0006-slack-bot-frontend-supersedes-open-webui.md)).
It stores a small metadata-only index but no persistent document mirror,
chunks, embeddings, or vector index.

Two supported operating modes share the same source:

- **Slack deployment (primary):** Docker Compose on the MHAB NUC in the home
  DMZ. The bot keeps an outbound-only posture: Slack Socket Mode (WSS),
  self-hosted OpenAI-compatible LLM gateway, Google Drive API, and a
  systemd-timer poll-merge auto-deploy from GitHub. See
  [Server deployment](ai-docs/deployment.md).
- **Windows prototype (sidecar-only):** the batch launchers install and run
  the Drive sidecar locally on loopback for development.

## Slack quick start

1. Create the Slack app (Socket Mode; scopes `app_mentions:read`,
   `chat:write`, `channels:history`, `groups:history`, `im:history`,
   `im:write`) and invite it to a channel.
2. Fill `deploy/.env` and `deploy/secrets/{drive-search.env,slack-bot.env,google-oauth-client.json}`.
3. `./scripts/preflight.sh && docker compose up -d && ./scripts/smoke-test.sh`.
4. Mention the bot with a question about a known nested Drive document and
   read the cited in-thread answer.

See the [Google Drive integration](ai-docs/integrations/google-drive-search.md)
and [LLM gateway integration](ai-docs/integrations/llm-gateway.md).

The current version is in [`VERSION`](VERSION); release notes are in
[`CHANGELOG.md`](CHANGELOG.md) and on the repository's GitHub releases. Every
merge to `main` additionally publishes `:main` and immutable
`:main-<shortsha>` images that the NUC auto-deploys.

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

Never commit `.env`, OAuth client JSON, refresh tokens, backups, certificates,
or private keys.
