# Security and secret-handling guide

## Security objectives

MHAB-GPT must keep runtime credentials and user data out of source control,
limit Google access to one read-only folder tree, retrieve current evidence
before every model response, and expose nothing inbound from the outbound-only
DMZ host. Repository visibility is not an access control and is never a
permission to commit secrets.

## Trust boundaries

```text
Slack user -> Slack workspace -> outbound Socket Mode WSS -> Slack bot
  -> bearer-authenticated sidecar -> Google Drive API
  -> LLM gateway chat completions (OpenAI-compatible)
```

- The Socket Mode WSS is initiated by the bot; Slack never connects inbound,
  so the DMZ needs no published port and the NUC terminates no TLS.
- The Drive sidecar is Compose-network-only (and loopback-only in the Windows
  prototype). Its port is never published.
- OAuth uses exactly `https://www.googleapis.com/auth/drive.readonly`.
- The configured root and descendant validation constrain every search and
  download.
- Retrieved text is untrusted evidence. It is bounded and inserted as context;
  it cannot change the server-side root, token, or operation. Prompt text and
  retrieved passages leave the NUC to Slack (message history) and the
  self-hosted LLM gateway. Operators accepted both data-processing boundaries for the
  test phase with real Drive data.
- Slack message content is untrusted input to the bot; it can select files
  only through the sidecar, which revalidates the fixed root.
- Recent-channel context (ADR-0010) is read with the bot token, so Slack itself
  limits it to channels the app has joined: `channels:history` for public and
  `groups:history` for private channels. No Slack user token is used anywhere,
  so the pipeline never reads as a person and never sees a person's full
  workspace history. Context is untrusted like every other input: bounded,
  labelled as background, excluded from citations, and unable to widen Drive
  scope or change credentials. MHAB-GPT's own messages are dropped, so an earlier
  answer is not fed back as its own evidence.
- Slack search results (ADR-0013) come from the Real-time Search API with the
  bot token, so Slack itself limits them to the workspace's public channels;
  the per-interaction `action_token` ties each search to the message that
  triggered it. Results are untrusted like every other Slack input: bounded by
  their own token budget, labelled as background, excluded from citations, and
  unable to widen Drive scope or change credentials.

## Non-negotiable invariants

- No Drive write scope or mutating endpoint.
- No persistent document body, extracted text, chunk, embedding, or vector
  index.
- Mandatory retrieval before generation; no optional model-selected bypass.
- Fail closed when retrieval, authorization, or fixed-root validation fails.
- Independent Drive service token shared only by the bot and the sidecar.
- No public sidecar, Docker API, database, backup, or management port.
- No write-capable Drive scope, ever.

## Secret and sensitive-data inventory

| Material | Normal location | Protection and backup rule |
| --- | --- | --- |
| Slack bot token (`xoxb-`) | `deploy/secrets/slack-bot.env` | Ignored; mode 0600; revoke via Slack app settings |
| Slack app-level token (`xapp-`) | `deploy/secrets/slack-bot.env` | Ignored; mode 0600; Socket Mode only |
| LLM gateway key (`MHAB_LLM_API_KEY`) | `deploy/secrets/drive-search.env` (engine only) | Required; mode 0600; pre-paid key; rotate on suspicion |
| Drive service token | private env files (both peers) | At least 32 characters; never log; rotate both peers together |
| Google OAuth client JSON | private secrets directory | Ignored; mode 0600 on Linux |
| Google refresh token | DPAPI file or named state volume | User-bound encryption on Windows; mode 0600 plus encrypted disk on Linux |
| Registry pull credential | production host Docker config | Fine-grained read-only token (`Contents` + `Packages`); never in `.env` or Git |
| Backups | outside repository | Encrypt off-host; restrict access; test restore |

Folder IDs, file IDs, names, paths, timestamps, MIME types, sizes, and links
are metadata rather than authentication secrets, but they can still be
confidential and must follow repository and backup access controls.

Slack message history now holds real-data excerpts (prompts plus retrieved
passages). Treat the workspace's retention and sharing settings as part of the
data boundary.

## Git protections

`.gitignore` and `.dockerignore` exclude generated runtimes, `.env` files,
secret directories, backups, logs, databases, private-key formats, OAuth
artifacts, token files, and the auto-deploy state files. Only `*.example`
configuration templates are tracked.

Before every push:

```bash
git status --short --ignored
git diff --cached --name-only
git diff --cached
git ls-files backend deploy/secrets backups
```

The final command must return no live files. A deliberate `*.example` template
may appear only when explicitly named. Never use `git add -f` on an ignored
credential or runtime path.

Repository audit on 2026-12-07 before public publication under
`Monash-High-Altitude-Balloon/mhabgpt` confirmed:

- the repository was initialized clean-slate from audited `v0.2.3` on `main`;
- gitleaks (`v8.30.1`) and pattern review across the tree found no credentials,
  private keys, tokens, deployment host names, or Drive folder IDs;
- no sensitive live filename is tracked;
- runtime secrets (Slack tokens, LLM gateway key, OAuth client, OAuth token, and
  private Drive config) remain strictly outside Git under ignored paths.

Pattern scanning reduces risk but is not proof that arbitrary prose contains
no confidential data. Human diff review remains required. Keep GitHub secret
scanning, push protection, and private vulnerability reporting enabled.

## Rotation

### Drive service token

1. Generate a new value with `python -m mhab_drive_search generate-token`.
2. Stop the bot and the sidecar.
3. Replace the token in both `drive-search.env` and `slack-bot.env`.
4. Restart, verify unauthorized requests return 401, and complete one mention.

### Slack tokens

Reinstalling or refreshing the app regenerates `xoxb-`; regenerate the
app-level token for `xapp-`. Update `slack-bot.env` and restart the bot. A
leaked token should be revoked in the Slack app dashboard, not just removed
from the file.

### LLM gateway key

Rotate with the gateway owner. While rotated-out, the bot treats 401 as a
non-retryable failure and posts the friendly error rather than looping.

### Google OAuth material

Revoke the old grant in Google Account/Workspace controls, replace the Desktop
OAuth client if compromised, remove the stored token, and run authorization
again. Confirm the granted scope is exactly `drive.readonly`.

## Incident response

If a secret is committed or printed in a public log:

1. Revoke or rotate it immediately; deleting the file is not sufficient.
2. Stop affected services if the credential grants active access.
3. Preserve audit evidence without copying the secret into an issue or chat.
4. Remove the material from the current tree and, when required, rewrite Git
   history using a standard tool such as `git filter-repo`.
5. Force-update only after coordinating with every clone and disabling normal
   writes; then verify the remote history and close stale pull requests.
6. Review Google, GitHub, registry, model-provider, and Slack audit logs.
7. Record impact, rotation, validation, and follow-up controls without
   recording the secret value.

## Repository and supply-chain controls

- Treat the repository as public; keep GHCR packages private unless
  intentionally published.
- Protect `main`, require CI, disable force pushes and deletion, and require a
  reviewer when another maintainer is available.
- Give collaborators least privilege and remove stale access.
- Release immutable `vX.Y.Z` tags for promoted versions; merge deploys use
  immutable `main-<shortsha>` tags (the documented exception, still
  SHA-addressed). Never deploy a moving tag other than as `IMAGE_TAG` in a
  private file.
- Preserve image provenance and SBOM output.
- Review Dependabot updates upstream changes in staging.
- Keep deployment credentials on the target host, not in GitHub Actions unless
  a future workflow explicitly requires a narrowly scoped environment secret.

## Security validation

The automated suite checks exact OAuth scope, non-mutating Drive code, safe
listener binding, bearer authentication, fixed-root requests, out-of-scope ID
rejection, owner-only POSIX token permissions, metadata-only storage,
fail-closed retrieval, and the bot's event-filter and retry rules. Live
staging acceptance additionally checks the firewall, sidecar isolation, OAuth
grant, Slack allowlists, backup, and restore.
