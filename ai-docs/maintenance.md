# Maintenance

Commands run from `/opt/mhabgpt/deploy` on the Ubuntu Slack host.

## Scheduled merge deploys

Normal operation needs nothing: `mhabgpt-deploy.timer` polls `origin/main`
about every two minutes and deploys published `main-<shortsha>` images (see
[deployment.md](deployment.md)). The operator only intervenes for pauses,
investigation after a rolled-back deploy, or promoted releases.

## Promoted release update

For an accepted `vX.Y.Z` release rather than a merge deploy:

```bash
cd /opt/mhabgpt/deploy
./scripts/backup.sh
# Edit only IMAGE_TAG in .env to the accepted release tag (for example v0.3.0).
./scripts/deploy-release.sh
```

`deploy-release.sh` runs preflight, pulls the exact tags, recreates the
containers, and smokes them. The poll-merge timer deploys the next merge
regardless of `IMAGE_TAG` in the file, so pinning a host to a released tag
means touching `origin/main` less often than the timer, or keeping the timer
paused while the release is under review.

## Backup and restore

`scripts/backup.sh` briefly stops the sidecar for a consistent snapshot and
writes checksummed archives beneath `MHAB_BACKUP_ROOT` (default
`/var/backups/mhabgpt`): both sidecar volumes, the private deployment files
(`.env`, both secret env files, the OAuth client JSON) and the rendered image
list. The bot is stateless and has nothing to back up. Move each backup to
encrypted off-host storage.

`scripts/restore.sh` verifies checksums and requires the explicit
`CONFIRM_RESTORE=yes` guard because it replaces current volume contents. It
deliberately does not start services afterward; the operator selects the
matching image versions and inspects secrets first. If the state volume is
restored from an older backup, plan for a Drive metadata rebuild rather than
re-authorization (the token is the durable part).

Retention target:

- daily backups for 14 days;
- weekly backups for 8 weeks;
- a pre-upgrade backup until the new release has passed its rollback window.

## Dependency updates

Review Dependabot pull requests (GitHub Actions, pip and Docker bases for
both packages) as proposals: merge when CI is green; the poller then deploys
them like any other merge. Do not auto-merge major bumps without reading
upstream notes.

Slack Socket Mode protocol and `slack-bolt` upgrades are low-risk glue; the
contract that matters is the sidecar's SSE endpoints and the gateway's
OpenAI chat-completions schema, both pinned by tests.

## Rollback

Failed merge deploys roll back automatically to the last-good
`main-<shortsha>` images (state in `.deploy-state`). Manual rollback of a
promoted release:

1. Stop the poller (`touch .deploy-paused`).
2. Set `IMAGE_TAG` in `.env` to the previous release and run
   `./scripts/deploy-release.sh`.
3. Confirm smoke and a real mention, then remove the sentinel.

Bot and sidecar state is backward-compatible within a minor release: the
metadata index rebuilds itself when its schema marker mismatches, and the
OAuth token format is stable.

## Cleanup

- `docker volume ls` should show only the two `drive-search-*` volumes plus
  the retired `open-webui-data` until the owner confirms the Slack-only flow
  (then `docker volume rm mhabgpt_open-webui-data`).
- Old `main-<sha>` image tags accumulate in GHCR; prune with the standard
  GitHub package cleanup policy (keep the last-good and current tags).
- The metadata cache volume can be deleted deliberately to force a cold
  rebuild; the state volume (OAuth token) must never be deleted casually.
