# Architecture

## Overview

MHAB-GPT has a Windows prototype mode and a portable Ubuntu server mode. Both
use the same Open WebUI filter and read-only Google Drive sidecar. The Windows
launcher is foreground and loopback-only; the server uses two containers on an
unpublished Compose network behind Nginx Proxy Manager.

```text
start-open-webui.bat
    |
    |-- creates/checks project-local Python runtime
    |-- installs pinned Open WebUI release when absent
    |-- applies the exact-name branding compatibility patch
    |-- idempotently configures the mandatory Drive filter and model preset
    |-- starts the read-only Drive sidecar in the same console
    `-- runs open-webui serve in the foreground
            |
            |-- HTTP: 127.0.0.1:8080
            |-- state: backend/shared/data
            `-- model caches: backend/shared/cache

            |-- Drive HTTP: 127.0.0.1:8091
            |-- Drive OAuth: drive.readonly only
            |-- Drive scope: fixed configured folder and descendants
            |-- Drive metadata index: SQLite/FTS5, no document content
            `-- Drive document processing: memory only
```

## Ubuntu server topology

```text
public HTTPS -> Nginx Proxy Manager -> VM LAN port -> open-webui:8080
                                                       |
                                  mandatory filter -> drive-search:8091
                                                       |
                                                       `-> Google Drive API
```

The Open WebUI image is derived from the exact pinned upstream tag solely to
apply the documented branding patch and include the idempotent configuration
job. The Drive sidecar has its own minimal Python 3.11 image. Production pulls
immutable release tags from private GHCR; it does not build a moving branch.

Named volumes hold Open WebUI data, the writable OAuth token, and the
metadata-only Drive index. The OAuth client JSON and environment files are
host-mounted secrets outside Git. The sidecar is never published to the host.

An Open WebUI filter attached to the MHAB-GPT model calls the sidecar before
every chat request, replaces stale evidence with current evidence, and then
passes the bounded prompt to the existing LiteLLM model connection.

## Standards-first rule

Implementation must prefer documented Open WebUI features, official Google
APIs, and maintained upstream components. Custom glue is permitted only where a
stated requirement is not met by those options, and it must be the smallest
replaceable adapter. This rule is binding in `AGENTS.md` and explained in
[ADR-0004](decisions/0004-standards-first-integration.md).

The Drive sidecar is that narrow exception: Open WebUI's picker is manual,
`oikb` and external knowledge require a persistent index, and MCP/OpenAPI tools
are model-selected rather than mandatory. The adapter therefore uses official
Drive/OAuth libraries and a supported Open WebUI model filter instead of
inventing authentication, storage, or a tool protocol.

## Repository layout

```text
mhabgpt/
|-- start-open-webui.bat          # Bootstrap and foreground server launcher
|-- customizations/
|   |-- apply_branding.py         # Idempotent exact-name compatibility patch
|   |-- configure_drive_grounding.py # Idempotent database configuration
|   `-- drive_grounding_filter.py # Mandatory Open WebUI retrieval filter source
|-- drive-search/                 # Read-only Google Drive sidecar source
|   `-- Dockerfile                # Minimal Linux sidecar image
|-- deploy/
|   |-- compose.yaml              # Single-VM production topology
|   |-- open-webui.Dockerfile     # Pinned upstream image plus customizations
|   |-- scripts/                  # Preflight, deployment, smoke, backup, restore
|   `-- secrets/*.example         # Safe configuration templates only
|-- .github/workflows/            # Linux CI and immutable GHCR releases
|-- setup-drive-search.bat        # Installs the sidecar's small environment
|-- authorize-drive-search.bat    # One-time OAuth and scope verification
|-- start-drive-search.bat        # Foreground sidecar launcher
|-- ai-docs/                      # Maintainer and operator documentation
|-- backend/                      # Generated; ignored by Git
|   |-- releases/
|   |   `-- 0.11.4/.venv/        # Pinned application release
|   |-- runtime/
|   |   |-- python/               # uv-managed CPython 3.11
|   |   `-- uv-cache/             # Download/build cache
|   `-- shared/
|       |-- data/                 # Durable application state and secret key
|       |-- cache/                # Downloaded ML/model caches
|       `-- secrets/drive-search/ # Private sidecar config and encrypted OAuth token
|-- .gitignore
`-- README.md
```

## Persistence boundaries

`backend/shared/data/` is the critical durable directory. It contains the
SQLite database, accounts, chats, configuration, uploads, generated files, and
`.webui_secret_key`. Losing this directory loses instance state.

`backend/shared/cache/` contains reproducible downloaded assets, including the
default embedding model. It can be recreated, but retaining it avoids a large
download and slow first startup.

`backend/releases/` and `backend/runtime/` are generated dependencies. They can
be recreated from the launcher and the pinned release value.

`drive-search/.venv/` is a generated, reproducible environment. Drive document
content is never a persistence boundary: it is fetched and extracted in memory
for one request. `backend/shared/cache/drive-search/metadata.sqlite3` contains
only file/folder metadata and is incrementally refreshed using Drive Changes.

On the Ubuntu server, equivalent boundaries are the `open-webui-data`,
`drive-search-state`, and `drive-search-cache` named volumes. The state volume
contains the POSIX mode-0600 OAuth token; full at-rest protection comes from
encrypted VM storage and encrypted off-host backups. The Windows DPAPI token
cannot be copied to Linux and requires a one-time server authorization.

## Runtime configuration

The launcher owns the following material configuration:

| Setting | Value | Reason |
| --- | --- | --- |
| Open WebUI release | `0.11.4` | Reproducible deployments |
| Python | `3.11`, managed by `uv` | Supported runtime with isolated dependencies |
| Bind host | `127.0.0.1` | Local-machine access only |
| Port | `8080` | Open WebUI default Python port |
| Display name | `MHAB-SEARCH` | Access-portal (frontend) identity |
| Model preset | `MHAB-GPT vX.Y.Z` | Engine identity, versioned from `VERSION` |
| Uvicorn workers | `1` | Required for the local SQLite/Chroma arrangement |
| Allowed origins | `127.0.0.1:8080`, `localhost:8080` | Restricts browser origins to the local instance |
| Drive sidecar host | `127.0.0.1` | Prevents network access from other machines |
| Drive sidecar port | `8091` | Separate operational and security boundary |
| Drive OAuth scope | `drive.readonly` | Permits viewing/downloading but no modification |
| Drive evidence budget | `8,000` estimated tokens | Bounds model context and data transfer |
| Drive metadata shortlist | `50` files | Bounds the LLM planning call |
| Parsed files per round | `5` | Bounds downloads and extraction |

Package, Python, Hugging Face, Sentence Transformers, Torch, and TikToken caches
are explicitly redirected beneath `backend/`. The setup does not install Open
WebUI or Python globally. The pre-existing `uv` executable is used only to
bootstrap a missing release.

## Process lifecycle

Open WebUI runs in the visible launcher console rather than as a service. The
Drive sidecar shares that console. Closing it ends both processes. Normal
shutdown is Ctrl+C; wait for ports 8080 and 8091 to close before answering `Y`
if Windows asks whether to terminate the batch job.

## Network and security boundary

- The server listens only on `127.0.0.1`; other machines cannot connect.
- CORS is restricted to the two local URL forms.
- Chat requests use the configured remote LiteLLM backend. Prompts, attachments,
  and model responses sent through that connection leave the local machine even
  though the MHAB-GPT web interface itself is local-only. See the
  [LiteLLM integration guide](integrations/litellm.md).
- The generated secret key is stored with application data and must remain
  private and stable across restarts.
- Retrieved Drive passages enter the prompt and therefore leave the local
  machine through `litellm.example.org`. The sidecar itself retains no document
  content.
- The sidecar accepts only a loopback bearer-authenticated retrieval operation.
  Its OAuth token is encrypted for the authorizing Windows account and requests
  exactly `drive.readonly`.
- No TLS is configured because traffic never leaves the local loopback
  interface.
- Do not change the host to `0.0.0.0` without a separate authentication,
  reverse-proxy, TLS, and hardening review.

In Compose, Open WebUI reaches `http://drive-search:8091`. The sidecar binds
all container interfaces but has no host `ports` entry, retains bearer
authentication, and accepts only the fixed-root retrieval API. Open WebUI is
the only published service and NPM supplies public TLS. The VM firewall limits
that published port to the NPM host.
