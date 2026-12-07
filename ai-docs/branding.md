# Branding

## Desired identity

Two names are used deliberately (operator decision, 2026-12-07):

| Name | What it is | Where users see it | Set by |
| --- | --- | --- | --- |
| `MHAB-SEARCH` | The access portal: the branded Open WebUI frontend | Top-left app name, browser tab title, sign-in and footer | `WEBUI_NAME` (`deploy/compose.yaml`, `start-open-webui.bat`) |
| `MHAB-GPT vX.Y.Z` | The model and retrieval engine behind the portal: the Drive-grounded model preset, filter and sidecar | Model list and picker; GitHub releases | Configurator from `VERSION` |

The repository, packages, images and release tags keep the project name
`mhabgpt` / MHAB-GPT. Do not rename the model to MHAB-SEARCH or the portal to
MHAB-GPT.

## License constraint

Open WebUI 0.6.6 and later protect their default branding. The exact-name
customization in this repository relies on the documented small-scale exemption
for deployments with 50 or fewer users in a rolling 30-day period:

<https://docs.openwebui.com/license/>

Before increasing the deployment beyond that threshold, remove the exact-name
patch and retain Open WebUI branding, or obtain the required permission/license.

## Implementation

The launcher sets:

```bat
set "WEBUI_NAME=MHAB-SEARCH"
```

The Ubuntu deployment sets the same value in `deploy/compose.yaml`.

Open WebUI normally appends an attribution suffix to custom names. Before each
start, `customizations/apply_branding.py` makes an idempotent, version-local
adjustment inside the installed virtual environment so the configured name is
used exactly. The original bundled frontend and executable remain the launch
targets.

The patch is intentionally conservative:

- It changes only the known suffix logic.
- Repeated runs do nothing after the change is present.
- If the upstream implementation changes but still contains the suffix
  operation, startup stops with a review-required error.
- Installing a fresh release reapplies the patch to that release only.

## Verification

With the server running:

```powershell
(Invoke-RestMethod http://127.0.0.1:8080/api/config).name
```

Expected result: `MHAB-SEARCH`. The model list separately shows `MHAB-GPT vX.Y.Z`.

If a browser still shows an older label after the API reports the new value,
perform a hard refresh or close and reopen the tab.
