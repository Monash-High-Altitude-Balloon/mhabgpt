# Slack host deployment (MHAB NUC)

## Supported topology

The production-class host is the **MHAB NUC**: Ubuntu 24.04, Docker Engine
plus the Compose plugin, a static address in the home rack's DMZ (host name,
address and VLAN are deployment identifiers kept in private configuration).
The DMZ firewall posture is the defining constraint:

- `dmz` zone `input=DROP`, `forward=DROP` except `dmz→wan`;
- `dmz_no_private` silently drops RFC1918/CGNAT destinations, so the rack
  LiteLLM host is unreachable from the DMZ;
- zero inbound forwarding targets the DMZ, and the rack Tailscale advertises
  only its own range — MHAB reaches the NUC over their own tailnet.

Consequence: **only outbound connections to public addresses on 443 work**.
The stack publishes no ports and terminates no TLS; the bot reaches Slack
through an outbound Socket Mode WSS; deploys poll GitHub instead of receiving
webhooks.

```text
Internet (outbound 443 only)
  slack.com     Socket Mode WSS + Web API
  <gateway host>  LLM gateway chat completions (self-hosted, OpenAI-compatible; used by the engine)
  *.googleapis.com  Drive API
  github.com    git fetch (poll)
  ghcr.io       image pull (plus *.blob.core.windows.net redirects)
```

## One-time NUC preparation (operator on MHAB's tailnet)

The NUC is not directly reachable from the rack workspace; maintenance flows
through GitHub and, for one-time setup, MHAB's tailnet SSH.

1. Confirm/close the DMZ VLAN's device-side acceptance matrix so the DMZ
   posture is formally APPLIED.
2. Install current Ubuntu 24.04 updates, Docker Engine and the Compose plugin
   from Docker's supported repository. There are no host snapshots here: the
   named-volume backups from `scripts/backup.sh` are the restore story.
3. Clone the repository to `/opt/mhabgpt` on `main`.
4. Copy `deploy/.env.example` to `deploy/.env`; copy both
   `deploy/secrets/*.example` files; put the Google Desktop OAuth client JSON
   at `deploy/secrets/google-oauth-client.json`.
5. Set `chmod 600` on the three env files and `chmod 700` on `secrets/`.
6. Fill every placeholder. Generate an independent random value for
   `MHAB_DRIVE_SERVICE_TOKEN` and repeat the same value in both
   `drive-search.env` and `slack-bot.env` (test phase).
7. Create a **read-only GHCR token** (fine-grained, this repository,
   `Contents: read` + `Packages: read`) and `docker login ghcr.io` with it.

Never send these files through Git, issue attachments, chat, or CI logs.

## Slack app prerequisites

Owner provides both tokens:

- bot token `xoxb-…` with scopes `app_mentions:read`, `chat:write`,
  `channels:history` (plus `groups:history` for private channels),
  `files:write` (equation images in answers),
  `im:history`, `im:write`;
- app-level token `xapp-…` with `connections:write`;
- subscribed bot events: `app_mention`, `message.im`;
- **Socket Mode enabled**; the app invited to every allowlisted channel.

## First start on the NUC

```bash
cd /opt/mhabgpt/deploy
./scripts/preflight.sh
docker compose up -d drive-search
```

Authorize Google Drive headlessly over an SSH tunnel from the admin
workstation (`ssh -L 8765:127.0.0.1:8765 operator@<nuc-address>`):

```bash
docker compose run --rm -p 127.0.0.1:8765:8765 drive-search \
  python -m mhab_drive_search authorize --headless \
  --oauth-host 0.0.0.0 --oauth-port 8765
docker compose run --rm drive-search python -m mhab_drive_search verify
```

Then start the whole stack and smoke it:

```bash
docker compose up -d
./scripts/smoke-test.sh
```

The smoke test checks that the engine reports `answer_configured: true` and
sends one minimal chat completion to `MHAB_LLM_BASE_URL` from inside the
engine container (proves gateway reachability, a valid `MHAB_LLM_API_KEY`, and
a resolvable model, at a few tokens' cost). A typo in an `MHAB_LLM_*` value
does not stop the engine from starting; this check is the gate. The bot check
accepts `ok` **and** `degraded`: the bot answers `HTTP 503` while its engine
probe cannot report `ready` (an unverified Drive root is enough), and
`auto-deploy.sh` rolls back on a failed smoke test, so a degraded bot must not
reject the release. Mention the
bot in an allowlisted Slack channel with a known
nested Drive document question and confirm the cited in-thread answer.
There is no signup, administrator account, or NPM configuration to do:
those died with Open WebUI.

## Cutover to the engine answer endpoint (ADR-0009)

The first deploy that contains the bot switch needs, **before** the merge
reaches the host:

1. `MHAB_LLM_BASE_URL`, `MHAB_LLM_API_KEY` (and optionally the model and
   reasoning settings) in `secrets/drive-search.env`, with the same gateway
   key the bot used. Preflight refuses to deploy without them.
2. Optionally `ENGINE_TIMEOUT_SECONDS` in `secrets/slack-bot.env`. The old
   `LLM_*`, model, reasoning and budget lines there are ignored and can be
   deleted afterwards, which leaves the engine as the only key holder.

Then confirm one cited in-thread answer as usual.

## Merge-deploy runbook (poll-merge)

`.github/workflows/publish-main.yml` publishes `:main` and immutable
`:main-<shortsha>` images for both services on every merge to `main`.
`deploy/scripts/auto-deploy.sh`, driven by the `mhabgpt-deploy.timer` systemd
unit (≈ every 2 minutes, `flock` non-blocking), performs each tick:

1. Exit 0 immediately if `deploy/.deploy-paused` exists (maintenance
   sentinel: `touch` to pause, `rm` to resume).
2. `git fetch origin main`; exit 0 when `origin/main` equals the recorded
   `deployed_sha` in `deploy/.deploy-state`.
3. Fast-forward the local checkout and run `scripts/preflight.sh`.
4. Export `IMAGE_TAG=main-<shortsha>` (shell env wins over `.env`, which
   stays admin-owned) and `docker compose pull`. A not-yet-published tag
   retries on later ticks; after five consecutive misses the journal logs a
   loud error (the publish workflow probably failed).
5. `docker compose up -d --remove-orphans`, wait for both healthchecks, then
   `scripts/smoke-test.sh`.
6. Success: record the new SHA and `RepoDigests` in `.deploy-state`.
   Failure: stop, revert `IMAGE_TAG` to the last-good SHA, `up -d`, exit 1
   (visible in `journalctl -u mhabgpt-deploy`).

Install the units once (documented operator step):

```bash
sudo cp /opt/mhabgpt/deploy/systemd/mhabgpt-deploy.{service,timer} /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now mhabgpt-deploy.timer
```

Verify the timer fires, finds no change, and exits 0:
`systemctl list-timers mhabgpt-deploy.timer` and
`journalctl -u mhabgpt-deploy -n 20`.

Branch protection on `main` (CI checks required before merge) is the human +
CI gate the poller relies on; every origin/main HEAD should be deployable.

## Acceptance before declaring the test phase live

- @mention in an allowlisted channel answers in-thread with Drive
  title/date/URL citations for a known nested document.
- The same question is answerable in a DM; non-allowlisted channels are
  silent (or reply politely, per `SLACK_NON_ALLOWED_BEHAVIOR`).
- A file outside the fixed root (readable by the account) is never returned.
- `docker compose stop drive-search` → the next mention gets a visible
  fail-closed error, never a memory answer; the sidecar shows `unhealthy`.
- Restarting the bot container reconnects Socket Mode with no Drive
  re-authorization.
- A merged test PR reaches the running stack within ~5 minutes with no manual
  action; `touch deploy/.deploy-paused` idles the poller.
- A gateway limit or outage storm (429/5xx) produces
  retries plus a friendly error message, and the
  bot log shows the retry count.

## Migration notes from the Open WebUI host

- No Drive re-authorization when starting fresh volumes on the NUC (the
  Windows DPAPI token never moved to Linux anyway).
- The `open-webui-data` volume becomes cold data: stop referencing it in
  Compose, keep it for one release, then `docker volume rm` after the owner
  confirms the Slack-only flow.
- The bot is stateless: container restart loses nothing because thread
  history is fetched from Slack per request.
