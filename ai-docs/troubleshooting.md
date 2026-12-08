# Troubleshooting

Ubuntu Slack host unless stated. Commands run from `/opt/mhabgpt/deploy`.

## The bot never answers a mention

1. `docker compose ps` — both services `healthy`?
2. `docker compose exec -T slack-bot python -c "import json, urllib.request; print(json.load(urllib.request.urlopen('http://127.0.0.1:8092/health', timeout=5)))"` —
   `websocket_connected` true?
3. Is the app invited to the channel, and is the channel allowlisted (or the
   allowlist empty)?
4. Did the event type subscribe `app_mention` and is Socket Mode enabled on
   the app? A `degraded` health with `websocket_connected=false` plus
   reconnect errors in `docker compose logs slack-bot` points at egress to
   `slack.com` or the `xapp-` token.

## A status message appears but no answer arrives

Check `docker compose logs slack-bot`:

- `LLM call failed (HTTP 429 …); retry …` or `LLM call failed (HTTP 500 …)`
  — a gateway rate limit or an upstream blip (the self-hosted gateway can
  answer `litellm … Connection error` as a 500). Retries are logged; when
  exhausted the bot posts a friendly error naming the retry count. Raise
  `LLM_MAX_RETRIES`/`LLM_RETRY_MAX_SECONDS` if storms are routine.
- A 401 — `LLM_API_KEY` is absent, wrong, or spent; a pre-paid key that ran
  out behaves like a permanent auth failure.
- An HTTP 400 naming the model — the gateway renamed or dropped the model
  id; check `GET $LLM_BASE_URL/models` on the gateway and update
  `SLACK_ANSWER_MODEL` / `SLACK_PLANNER_MODEL`.
- A posted fail-closed error — retrieval failed; see the sidecar next.

## “Drive retrieval failed” in-thread

1. `docker compose ps` shows `drive-search` `unhealthy`? Then read
   `docker compose logs drive-search`.
2. Sidecar `/health`:
   - `configuration_required` — OAuth client JSON or service token missing in
     `secrets/drive-search.env`.
   - `authorization_required` — run the headless authorize flow from
     [deployment.md](deployment.md).
   - `verification_pending` is normal until the first retrieval succeeds.
3. A `401 invalid service token` in sidecar logs means
   `MHAB_DRIVE_SERVICE_TOKEN` differs between `drive-search.env` and
   `slack-bot.env`.

## Auto-deploy is not updating the stack

```bash
systemctl list-timers 'mhabgpt-deploy*'
journalctl -u mhabgpt-deploy --since '-1h' | tail -40
```

- No timer entries: `sudo systemctl enable --now mhabgpt-deploy.timer`.
- `Paused …` in the journal: `.deploy-paused` still exists.
- Repeated `not published yet` lines: the publish workflow for the merge is
  still running or failed; after five ticks the poller logs a loud error.
- `local main has diverged`: someone committed or checked out on the NUC;
  reconcile `/opt/mhabgpt` manually.
- A rollback line: the new SHA failed health/smoke; investigate before the
  next merge (`deploy-release.sh` style manual redeploy after a fix).
- Egress failures (`Failed to fetch`, TLS errors): the DMZ must allow
  outbound 443 to `github.com` and `ghcr.io` (plus
  `*.blob.core.windows.net` redirects).

## Pulls fail with “denied” or “unauthorized”

The GHCR credential in the host's Docker config expired or lacks
`Packages: read`. Re-run `docker login ghcr.io` with the read-only token; it
lives only in the host's Docker config, never in `.env`.

## Drive answers cite the wrong or an old document

- Retrieval prefers the newest same-folder apparent version; confirm the file
  is under the fixed root and not trashed.
- `modifiedTime` proves recency, not approval; older versions appear in
  notices.
- The planner is bounded: ask a narrower question, or check notices for
  “no extractable evidence” rounds.

## Bot restart loop after an env edit

`Settings` validation failures exit at startup: a token without its `xoxb-` /
`xapp-` prefix, a public `MHAB_DRIVE_SERVICE_URL` host, an empty
`LLM_BASE_URL` or `LLM_API_KEY`, or a bad enum. `docker compose logs slack-bot` shows the
pydantic error naming the variable.

## Port 8091/8092 already in use (development workstation)

Inside Compose this cannot happen (unpublished). On an Ubuntu workstation
running both services natively, two checkouts can collide: stop one, or
override `MHAB_DRIVE_PORT` / `HEALTH_PORT`.

## Slack posts “Something went wrong”

An unexpected error inside the handler; the traceback is in
`docker compose logs slack-bot`. The thread lock releases either way, so the
next mention works normally.
