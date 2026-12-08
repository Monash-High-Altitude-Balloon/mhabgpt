# Operations (Slack host)

Ubuntu 24.04 on the MHAB NUC. Commands run from `/opt/mhabgpt/deploy` unless
stated. The Windows prototype and its batch launchers were removed in `0.3.0`:
the project targets Ubuntu only.

## Start and stop

```bash
docker compose up -d          # start both services
docker compose stop slack-bot # bot only (sidecar keeps running)
docker compose down           # stop everything (volumes survive)
```

On boot Docker restarts the stack (`restart: unless-stopped`); the poll timer
starts 2 minutes after boot (`OnBootSec=2min`).

## Health checks

Sidecar (inside its container, no token needed):

```bash
docker compose exec -T drive-search python -c \
  "import json, urllib.request; print(json.load(urllib.request.urlopen('http://127.0.0.1:8091/health', timeout=5)))"
```

Expected after a successful retrieval: `status=ready`,
`authorized=true`, `root_verified=true`.

Bot (loopback health endpoint inside its container):

```bash
docker compose exec -T slack-bot python -c \
  "import json, urllib.request; print(json.load(urllib.request.urlopen('http://127.0.0.1:8092/health', timeout=5)))"
```

Expected: `status=ok`, `websocket_connected=true`,
`drive_service_ok=true`. `status=degraded` with
`websocket_connected=false` means Socket Mode is down (Slack credentials,
or egress to `slack.com` blocked).

Overall container state: `docker compose ps` (both should read `healthy`).

## Logs

```bash
docker compose logs --since 30m slack-bot
docker compose logs --since 30m drive-search
journalctl -u mhabgpt-deploy -n 50      # poll-deploy history
systemctl list-timers 'mhabgpt-deploy*' # next scheduled tick
```

Bot log lines worth knowing: `Socket Mode connected`,
`LLM call failed (…); retry n/…`, and per-question pipeline progress.

## Normal use

- Ask in an allowlisted channel: `@MHAB-GPT <question>`.
- Ask in a DM to the bot app.
- Thread replies continue with the thread's history; every request retrieves
  fresh evidence, and a follow-up retrieval round never re-reads files already
  tried in the same turn.
- One question per thread at a time; a second concurrent mention gets a
  "still working" reply.

## Maintenance windows

```bash
touch /opt/mhabgpt/deploy/.deploy-paused   # poller idles
rm    /opt/mhabgpt/deploy/.deploy-paused   # resumes on the next tick
```

Manual deploy of the current `origin/main` without waiting for the timer:

```bash
sudo systemctl start mhabgpt-deploy.service
journalctl -u mhabgpt-deploy -n 30
```

## State locations

| State | Location |
| --- | --- |
| OAuth refresh token | `drive-search-state` volume (`/var/lib/mhab-drive-search`) |
| Metadata index | `drive-search-cache` volume (`/var/cache/mhab-drive-search`) |
| Deployment env | `deploy/.env` (mode 0600) |
| Service secrets | `deploy/secrets/*.env` (mode 0600) |
| Poll-deploy state | `deploy/.deploy-state` (managed by the script) |
| Slack conversation memory | Slack itself (the bot stores nothing) |
