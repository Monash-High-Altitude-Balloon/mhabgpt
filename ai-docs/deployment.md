# Ubuntu server deployment

## Supported topology

Use one Ubuntu Server 24.04 LTS VM on either Proxmox or ESXi. The other host is
the preferred staging location. The initial production size is 4 vCPU, 8 GiB
RAM, and 60-100 GiB of virtual disk. Keep SQLite on the VM's block device, not
an SMB or NFS mount.

```text
Internet -> Nginx Proxy Manager -> VM:3000 -> Open WebUI:8080
                                               |
                                               `-> drive-search:8091 -> Google Drive API
```

Only the Open WebUI port is published. Port 8091 exists only on the Compose
network. That network is unpublished but still permits outbound access because
the sidecar needs Google APIs.

## One-time VM preparation

1. Install current Ubuntu security updates and Docker Engine plus the Compose
   plugin from Docker's supported repository.
2. Create a non-root deployment operator with SSH-key access and Docker access.
3. Clone the repository to `/opt/mhabgpt`.
4. Copy `deploy/.env.example` to `deploy/.env`.
5. Copy `deploy/secrets/drive-search.env.example` to
   `deploy/secrets/drive-search.env`.
6. Put the Google Desktop OAuth client JSON at
   `deploy/secrets/google-oauth-client.json`.
7. Set both environment files to mode `0600` and the secrets directory to
   `0700`.
8. Fill every placeholder. Generate independent random values for
   `WEBUI_SECRET_KEY` and `MHAB_DRIVE_SERVICE_TOKEN`.

Never send these files through Git, issue attachments, chat, or CI logs.

## Build and first start

For a staging build directly from the checked-out source:

```bash
cd /opt/mhabgpt/deploy
chmod +x scripts/*.sh
./scripts/build-local.sh
```

Leave `ENABLE_SIGNUP=true` only while the service is private. Open the VM port
from an administrator workstation, create the first Open WebUI account, and
confirm it became an administrator. Then set `ENABLE_SIGNUP=false` and apply:

```bash
docker compose up -d open-webui
```

Do not expose the public hostname until the administrator exists and signup is
disabled.

## Authorize Google Drive on a headless VM

Create an SSH tunnel from the administrator workstation:

```bash
ssh -L 8765:127.0.0.1:8765 operator@server
```

Inside that SSH session, run:

```bash
cd /opt/mhabgpt/deploy
docker compose run --rm -p 127.0.0.1:8765:8765 drive-search \
  python -m mhab_drive_search authorize --headless \
  --oauth-host 0.0.0.0 --oauth-port 8765
```

Open the printed Google URL on the workstation, use the approved account, and
accept only `drive.readonly`. The localhost redirect crosses the SSH tunnel to
the temporary container. The refresh token is written to the named state
volume with owner-only permissions. Verify it:

```bash
docker compose run --rm drive-search python -m mhab_drive_search verify
docker compose up -d drive-search
```

## Install the mandatory filter and model preset

Stop Open WebUI before the one-shot database configuration:

```bash
docker compose stop open-webui
docker compose --profile tools run --rm configure
docker compose up -d open-webui
./scripts/smoke-test.sh
```

The command is idempotent. Run it again after changing the filter or upgrading
Open WebUI, while Open WebUI is stopped.

## Nginx Proxy Manager

Create one proxy host with:

- domain equal to `WEBUI_URL` and `CORS_ALLOW_ORIGIN`;
- scheme `http` and the VM LAN address/port 3000 as the forward target;
- WebSocket support enabled;
- a valid certificate, Force SSL, and HTTP/2 at the public edge;
- no caching of authentication or API routes.

Advanced configuration:

```nginx
proxy_buffering off;
proxy_cache off;
proxy_read_timeout 1800;
proxy_send_timeout 1800;
proxy_connect_timeout 1800;
```

If NPM is on another host, set `WEBUI_BIND_ADDRESS` to the VM's LAN address and
firewall port 3000 so only the NPM host can reach it. Management remains on
SSH/VPN. Never expose port 8091 or the Docker API.

## Acceptance before public cutover

- Login and logout work through the public hostname.
- Signup is disabled.
- `/health` is healthy and streaming responses work through NPM.
- MHAB-GPT is present and performs retrieval on every request.
- A known nested Drive document is found with its title, date, and URL.
- An accessible file outside the configured root is not returned.
- Stopping the sidecar causes MHAB-GPT to fail closed.
- Backup and restore have been exercised on staging.

The official upstream references are the Open WebUI documentation for
[updating](https://docs.openwebui.com/getting-started/updating/),
[hardening](https://docs.openwebui.com/getting-started/advanced-topics/hardening/),
[scaling](https://docs.openwebui.com/getting-started/advanced-topics/scaling/),
and [Nginx/NPM](https://docs.openwebui.com/reference/https/nginx/).
