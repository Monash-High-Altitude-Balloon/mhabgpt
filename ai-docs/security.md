# Security and secret-handling guide

## Security objectives

MHAB-GPT must keep runtime credentials and user data out of source control,
limit Google access to one read-only folder tree, retrieve current evidence
before every model response, and expose only Open WebUI through the approved
reverse proxy. Repository visibility is not an access control and is never a
permission to commit secrets.

## Trust boundaries

```text
browser -> HTTPS/NPM -> Open WebUI -> bearer-authenticated sidecar -> Google Drive API
                                  -> configured LiteLLM endpoint
```

- NPM terminates public TLS. Only NPM may reach the VM's published WebUI port.
- The Drive sidecar is loopback-only on Windows and Compose-network-only on
  Linux. Its port is never published.
- OAuth uses exactly `https://www.googleapis.com/auth/drive.readonly`.
- The configured root and descendant validation constrain every search and
  download.
- Retrieved text is untrusted evidence. It is bounded and inserted as context;
  it cannot change the server-side root, token, or operation.
- Prompts and retrieved passages sent to the configured LiteLLM model leave the
  local host. Operators must approve that data-processing boundary.

## Non-negotiable invariants

- No Drive write scope or mutating endpoint.
- No persistent document body, extracted text, chunk, embedding, or vector
  index.
- Mandatory retrieval before generation; no optional model-selected bypass.
- Fail closed when retrieval, authorization, or fixed-root validation fails.
- Stable, private `WEBUI_SECRET_KEY`; independent Drive service token.
- No public sidecar, Docker API, database, backup, or management port.

## Secret and sensitive-data inventory

| Material | Normal location | Protection and backup rule |
| --- | --- | --- |
| WebUI secret key | Windows data directory or `deploy/.env` | Ignored; stable; encrypted backup |
| Drive service token | private Drive config | At least 32 characters; never log; rotate both peers |
| Google OAuth client JSON | private secrets directory | Ignored; mode 0600 on Linux |
| Google refresh token | DPAPI file or named state volume | User-bound encryption on Windows; mode 0600 plus encrypted disk on Linux |
| Open WebUI database | ignored data directory or volume | Contains accounts, chats, uploads, and encrypted valves |
| Backups | outside repository | Encrypt off-host; restrict access; test restore |
| Registry pull credential | production host Docker config | Read-only package scope; never place in `.env` or Git |

Folder IDs, file IDs, names, paths, timestamps, MIME types, sizes, and links are
metadata rather than authentication secrets, but they can still be
confidential and must follow repository and backup access controls.

## Git protections

`.gitignore` and `.dockerignore` exclude generated runtimes, `.env` files,
secret directories, backups, logs, databases, private-key formats, OAuth
artifacts, and token files. Only `*.example` configuration templates are
tracked.

Before every push:

```powershell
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
- runtime secrets (WebUI key, OAuth client, OAuth token, and private Drive
  config) remain strictly outside Git under ignored paths.

Pattern scanning reduces risk but is not proof that arbitrary prose contains
no confidential data. Human diff review remains required. Keep GitHub secret
scanning, push protection, and private vulnerability reporting enabled.

## Rotation

### Drive service token

1. Generate a new value with `python -m mhab_drive_search generate-token`.
2. Stop Open WebUI and the sidecar.
3. Replace the token in the private sidecar configuration.
4. Rerun the Open WebUI configurator so its encrypted valve matches.
5. Restart, verify unauthorized requests return 401, and complete one chat.

### Google OAuth material

Revoke the old grant in Google Account/Workspace controls, replace the Desktop
OAuth client if compromised, remove the stored token, and run authorization
again. Confirm the granted scope is exactly `drive.readonly`.

### WebUI secret key

Treat rotation as a migration. Stop services, take an encrypted backup, replace
the key in all required runtime locations, rerun configuration, and expect
existing sessions or encrypted values to require reconfiguration.

## Incident response

If a secret is committed or printed in a public log:

1. Revoke or rotate it immediately; deleting the file is not sufficient.
2. Stop affected services if the credential grants active access.
3. Preserve audit evidence without copying the secret into an issue or chat.
4. Remove the material from the current tree and, when required, rewrite Git
   history using a standard tool such as `git filter-repo`.
5. Force-update only after coordinating with every clone and disabling normal
   writes; then verify the remote history and close stale pull requests.
6. Review Google, GitHub, registry, model-provider, and application audit logs.
7. Record impact, rotation, validation, and follow-up controls without recording
   the secret value.

## Repository and supply-chain controls

- Treat the repository as public; keep GHCR packages private unless
  intentionally published.
- Protect `main`, require CI, disable force pushes and deletion, and require a
  reviewer when another maintainer is available.
- Give collaborators least privilege and remove stale access.
- Release immutable tags; never deploy `latest`.
- Preserve image provenance and SBOM output.
- Review Dependabot updates and upstream Open WebUI changes in staging.
- Keep deployment credentials on the target host, not in GitHub Actions unless
  a future workflow explicitly requires a narrowly scoped environment secret.

## Security validation

The automated suite checks exact OAuth scope, non-mutating Drive code, safe
listener binding, bearer authentication, fixed-root requests, out-of-scope ID
rejection, owner-only POSIX token permissions, metadata-only storage, and
fail-closed filter behavior. Live staging acceptance additionally checks the
firewall, NPM, signup state, sidecar isolation, OAuth grant, backup, and restore.
