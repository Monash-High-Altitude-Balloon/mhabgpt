# ADR-0002: Small-scale exact-name branding

- Status: Historical (superseded by
  [ADR-0006](0006-slack-bot-frontend-supersedes-open-webui.md) in `0.3.0`)
- Date: 2026-09-29

## Context

The local instance must display `MHAB-GPT` rather than `Open WebUI`. The pinned
Open WebUI release normally appends an attribution suffix when `WEBUI_NAME` is
overridden. Open WebUI's documented license permits branding changes for
deployments with 50 or fewer users in a rolling 30-day period.

## Decision

Set `WEBUI_NAME=MHAB-GPT` in the launcher and apply a narrow, idempotent patch to
the installed release's suffix logic before startup. Keep the official bundled
frontend and executable unchanged as launch targets. Fail startup if the
upstream suffix implementation changes in an unrecognized way.

## Consequences

- The visible name is exactly `MHAB-GPT`.
- Fresh installs and new release directories receive the customization.
- Upstream changes can intentionally block startup until reviewed.
- The deployment must remain within the small-scale exemption or obtain the
  appropriate branding permission/license.

## Amendment (2026-12-07)

The frontend name is now `MHAB-SEARCH` (`WEBUI_NAME=MHAB-SEARCH`): it is the
access portal. `MHAB-GPT vX.Y.Z` remains the name of the Drive-grounded model
preset and engine. The same narrow suffix patch applies; only the configured
value changed. See [Branding](../branding.md#desired-identity).
