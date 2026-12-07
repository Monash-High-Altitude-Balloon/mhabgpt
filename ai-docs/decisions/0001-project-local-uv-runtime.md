# ADR-0001: Project-local uv runtime

- Status: Historical (the Windows prototype it described was removed in
  `0.3.0`; `uv` remains the recommended local development workflow)
- Date: 2026-09-29

## Context

The deployment must stay beneath the repository directory, run on Windows, and
stop with its visible launcher console. Docker is not installed on the host,
while `uv` is available. Open WebUI supports a Python 3.11 installation through
`uv`.

## Decision

Use `uv` to install managed Python 3.11 and a pinned Open WebUI release beneath
`backend/`. Keep application data, model caches, the package cache, and release
environments in separate project-local directories. Run the installed
`open-webui.exe` in the foreground from a root batch launcher.

## Consequences

- The installation is self-contained and reproducible.
- No Docker daemon or globally installed Open WebUI package is required.
- First startup is download-heavy and consumes several gigabytes.
- Upgrades require changing an explicit version and validating migrations.
- The launcher remains the lifecycle owner; this is not a background service.
