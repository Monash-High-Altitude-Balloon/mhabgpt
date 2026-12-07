# Troubleshooting

## Port 8080 is already in use

Identify the listener:

```powershell
$connection = Get-NetTCPConnection -LocalPort 8080 -State Listen
Get-CimInstance Win32_Process -Filter "ProcessId = $($connection.OwningProcess)" |
    Select-Object ProcessId, ExecutablePath, CommandLine
```

Do not stop an unknown process. If the executable and command line point into
this repository's `backend/` directory, first try closing its original console.
If that console no longer exists, stop only the verified PID:

```powershell
Stop-Process -Id <verified-project-pid>
```

## Installation fails during a download

Transient DNS or package-host errors can interrupt the first install. Run the
launcher again; `uv` reuses the project-local cache and resumes missing
downloads. Confirm normal DNS and HTTPS access if repeated retries fail.

## `uv` is not found

`uv` is required only when the pinned release or its Python environment is
missing. Install `uv`, ensure it is on `PATH`, and restart the launcher. An
already-complete release starts without `uv`.

## Branding patch failed

The upstream file layout or branding implementation likely changed. Do not
silence the check. Compare the target release's `open_webui/env.py` with
`customizations/apply_branding.py`, update the narrowly scoped patch, and then
rerun the launcher. Reconfirm the 50-user-or-fewer license exemption before
altering branding in a newer release.

## Browser still says Open WebUI

1. Check `(Invoke-RestMethod http://127.0.0.1:8080/api/config).name`.
2. If it returns `MHAB-GPT`, hard-refresh the browser.
3. If it returns another value, stop and restart through the launcher and read
   the branding-patch output.

## FFmpeg warning

Open WebUI can start and provide normal chat without FFmpeg. Audio conversion
and some speech workflows may not work until a compatible FFmpeg executable is
available. Any future FFmpeg installation should remain project-local to retain
the repository's self-contained design.

## Startup appears stuck on model loading

The first startup downloads the default embedding model and can take several
minutes. Progress is shown in the console. The cache is stored under
`backend/shared/cache/`; later starts should reuse it.

## Rebuild a damaged release

Stop the server and preserve `backend/shared/data/`. Move the damaged version
directory out of `backend/releases/`, then rerun the launcher so it creates a
clean environment. Do not delete or replace shared data as part of an
application-environment rebuild.

## Drive sidecar reports `configuration_required`

Run the sidecar setup and configuration commands from the
[Google Drive search guide](integrations/google-drive-search.md). Confirm that
`MHAB_DRIVE_CLIENT_SECRETS_PATH` is a full path to a Desktop OAuth client JSON
and that the generated service token remains at least 32 characters long.

## Drive sidecar reports `authorization_required`

Run `authorize-drive-search.bat` as the same Windows account that operates
MHAB-GPT. Sign into the personal Google account that can view the target folder.
If Google shows any permission beyond viewing/downloading Drive files, cancel
and inspect the OAuth client and requested scope before continuing.

## OAuth works and then expires repeatedly

An external Google OAuth consent application left in Testing status can issue
short-lived refresh authorization. Review the Google Cloud consent-screen
publication requirements. Do not solve this by granting a broader Drive scope.

## Drive retrieval returns no results

- Confirm the file is beneath the configured root, including through normal
  nested folders rather than only a separate shortcut.
- Confirm the authorizing personal account can open the file.
- Search for words that actually occur in its name or indexed text; the first
  implementation is lexical rather than semantic.
- Check whether the file is an image or scanned PDF requiring OCR.
- Check the sidecar console for download restrictions or unsupported formats.

## MHAB-GPT reports mandatory retrieval failed

The normal Open WebUI launcher starts the sidecar automatically. Check:

```powershell
Invoke-RestMethod http://127.0.0.1:8091/health
```

If the sidecar is absent, close and restart `start-open-webui.bat`. The launcher
reapplies the encrypted valves from the private configuration. Keep
`fail_closed` enabled; disabling it can allow answers that look grounded when
no Drive search occurred.

## Port 8091 is already in use

Use the same safe PID-identification procedure described for port 8080, but
substitute port `8091`. Stop a process only after verifying that its executable
and command line belong to this repository.
