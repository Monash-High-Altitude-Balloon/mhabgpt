# Windows prototype operations

## Prerequisites

- Windows 10 or later.
- `uv` available on `PATH` for the first installation or a new release.
- Internet access for the first dependency and model download.
- Approximately 5 GB of free disk space for the current release, runtime,
  package cache, and default embedding model.

For the Ubuntu/Docker deployment, use [Server deployment](deployment.md)
instead of this runbook.

After installation, ordinary startup does not require `uv`; the launcher runs
the installed release directly.

## Start

Double-click `start-open-webui.bat`, or run it from PowerShell:

```powershell
.\start-open-webui.bat
```

Keep the console window open. The first run can take several minutes because it
downloads Python, Open WebUI dependencies, and the default embedding model.
Interrupted package downloads are cached and normally resume on the next run.
The console also starts the read-only Drive sidecar and refreshes the mandatory
filter and `MHAB-GPT` model preset idempotently on every startup.

Open <http://127.0.0.1:8080>. The first account created in a new data directory
becomes the administrator.

To configure the remote model backend, follow the
[LiteLLM integration guide](integrations/litellm.md).

`start-drive-search.bat` remains available for isolated diagnostics, but is not
needed during normal operation. Initial installation and authorization are
covered by the [Google Drive search guide](integrations/google-drive-search.md).

## Stop

Preferred options:

1. Close the MHAB-GPT console window, which stops both listeners; or
2. Press Ctrl+C, wait for the server listener to close, and answer `Y` if
   Windows displays `Terminate batch job (Y/N)?`.

Do not end the batch job immediately after Ctrl+C while the child process is
still shutting down.

## Health checks

Check the web page:

```powershell
(Invoke-WebRequest -UseBasicParsing http://127.0.0.1:8080).StatusCode
```

Expected result: `200`.

Check the configured name:

```powershell
(Invoke-RestMethod http://127.0.0.1:8080/api/config).name
```

Expected result: `MHAB-GPT`.

Check whether the server is listening:

```powershell
Get-NetTCPConnection -LocalPort 8080 -State Listen
```

No result means the server is stopped.

Check the Drive sidecar without exposing credentials:

```powershell
Invoke-RestMethod http://127.0.0.1:8091/health
```

Expected result after a successful retrieval: `status` is `ready`,
`authorized` is `True`, and `root_verified` is `True`.

## Logs

Runtime logs are written to the launcher console. Keep the console visible when
diagnosing startup, model downloads, migrations, or provider connection issues.
The current setup does not configure a separate persistent log file.

## Normal data locations

| Data | Location |
| --- | --- |
| SQLite database | `backend/shared/data/webui.db` |
| Session signing key | `backend/shared/data/.webui_secret_key` |
| Uploads and application state | `backend/shared/data/` |
| Embedding/model cache | `backend/shared/cache/` |
| Installed application | `backend/releases/0.11.4/.venv/` |
| Drive sidecar environment | `drive-search/.venv/` |
| Drive private configuration | `backend/shared/secrets/drive-search/config.env` |
| Encrypted Drive OAuth token | `backend/shared/secrets/drive-search/google-token.dpapi` |
| Disposable Drive metadata index | `backend/shared/cache/drive-search/metadata.sqlite3` |
