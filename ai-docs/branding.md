# Branding

## Desired identity

| Name | What it is | Where users see it |
| --- | --- | --- |
| `MHAB-GPT` | The Drive-grounded assistant: bot, retrieval pipeline, and sidecar | The Slack app display name and every in-thread reply |
| `MHAB-GPT vX.Y.Z` | The release of the whole system | GitHub releases, image tags, and CHANGELOG |

The repository, packages, and images keep the project name
`mhabgpt` / MHAB-GPT. The Slack app itself is named so that mentions read
naturally (`@MHAB-GPT …`); it is configured in the Slack app dashboard, not
in this repository.

## History

The earlier frontend was a branded Open WebUI portal named `MHAB-SEARCH`,
whose exact-name display required a small-scale license exemption and a
version-sensitive patch. That portal, the patch, and the exemption tracking
were removed with Open WebUI in `0.3.0` (see
[ADR-0002](decisions/0002-small-scale-branding.md) and
[ADR-0006](decisions/0006-slack-bot-frontend-supersedes-open-webui.md)). Slack
owns presentation now, so there is no branding code left to maintain.

## Verification

Mention the bot in an allowlisted channel: the reply must come from the MHAB
app, cite Drive titles with dates and URLs, and carry no third-party portal
branding. The bot's own status and error notices are fixed strings in
`slack-bot/src/mhab_slack_bot/bot.py`.
