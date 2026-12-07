# Maintenance

This document covers both operating modes. Windows paths refer to the local
prototype. Ubuntu server commands run from `/opt/mhabgpt/deploy`.

## Server release update

Production consumes an exact GHCR tag created by the release workflow. After a
successful staging deployment and acceptance test:

```bash
cd /opt/mhabgpt/deploy
./scripts/backup.sh
# Edit only IMAGE_TAG in .env to the accepted release tag.
./scripts/deploy-release.sh
```

Stop Open WebUI and rerun the one-shot `configure` profile after a filter,
model-preset, or Open WebUI upgrade. Do not automatically deploy dependency
updates opened by Dependabot.

## Server backup and restore

`scripts/backup.sh` briefly stops Open WebUI for SQLite consistency and writes
checksummed archives beneath `MHAB_BACKUP_ROOT` (default
`/var/backups/mhabgpt`). It includes all named volumes and the private
deployment configuration. Move each backup to encrypted off-host storage.

Test restores on staging quarterly. `scripts/restore.sh` verifies checksums and
requires the explicit `CONFIRM_RESTORE=yes` guard because it replaces current
volume contents. It deliberately does not start services afterward; the
operator must select the matching image versions and inspect secrets first.

Retention target:

- daily backups for 14 days;
- weekly backups for 8 weeks;
- a pre-upgrade backup until the new release has passed its rollback window.

## Backup

Stop MHAB-GPT before copying its state. A consistent minimum backup contains:

```text
backend/shared/data/
```

Copying `backend/shared/cache/` is optional. It contains reproducible downloads
but avoids re-downloading the embedding model during disaster recovery.

Store backups outside the repository and protect them as sensitive data. They
may contain account details, chats, uploaded documents, provider credentials,
and the session signing key.

When Drive retrieval is enabled, separately preserve the Google OAuth Desktop
client JSON and the private sidecar configuration according to the
organisation's credential-handling policy. The DPAPI token is tied to the
authorizing Windows account; plan to reauthorize rather than relying on copying
that token to another computer or Windows profile. Drive documents do not need
local backup because the sidecar does not store them.

## Restore

1. Stop the server.
2. Preserve the current `backend/shared/data/` directory as a rollback copy.
3. Restore the complete backed-up data directory, including
   `.webui_secret_key`.
4. Start the pinned release and check the console for database migrations.
5. Verify the page, login, and `/api/config` health checks.

Do not merge individual SQLite files from different backups.

## Upgrade Open WebUI

The pinned version is the `OPEN_WEBUI_VERSION` value in
`start-open-webui.bat`. Use this runbook:

1. Read the target release notes and Python requirements.
2. Stop the server.
3. Back up `backend/shared/data/`.
4. Change `OPEN_WEBUI_VERSION` to the exact target version.
5. Start the launcher. It creates a separate
   `backend/releases/<version>/.venv/` and applies the branding patch.
6. Allow database migrations and model checks to finish.
7. Verify HTTP 200, the `MHAB-GPT` name, login, chats, uploads, and provider
   connections.
8. Retain the prior release until the new version is accepted.

The branding patch deliberately fails closed if Open WebUI changes the relevant
source structure. Review and update the patch rather than bypassing that error.

For the server image, change `OPEN_WEBUI_VERSION` in the safe example and CI
build argument together, build in CI, and validate the derived image on
staging. Production still promotes the resulting project release tag rather
than pulling upstream `latest`.

## Rollback

Database migrations may make a data directory incompatible with an older
release. A safe rollback uses both the previous application release and the
pre-upgrade data backup:

1. Stop the server.
2. Restore the pre-upgrade `backend/shared/data/` backup.
3. Restore the previous `OPEN_WEBUI_VERSION` value.
4. Start and validate the instance.

Do not point an older release at a database already migrated by a newer release
unless the upstream release notes explicitly confirm compatibility.

## Cleanup

After a successful upgrade and an appropriate retention period, obsolete
directories beneath `backend/releases/` may be removed. Never remove:

- The release named by `OPEN_WEBUI_VERSION`.
- `backend/shared/data/`.
- A pre-upgrade backup that is still inside its retention period.

The `uv` cache and model cache can be regenerated, but deleting them makes a
future install or startup slower and requires internet access.

`drive-search/.venv/` is also reproducible with `setup-drive-search.bat` and can
be removed after the sidecar is stopped. Never treat the contents of
`backend/shared/secrets/drive-search/` as disposable during an in-place repair;
preserve the configuration and reauthorize only when necessary.
