# ADR-0006: Slack bot front end supersedes Open WebUI

- Status: Accepted
- Date: 2026-12-07

## Context

MHAB-GPT moves to the MHAB NUC in the home rack's DMZ, where the firewall
allows only outbound connections to public addresses: no inbound webhook, no
inbound reverse proxy, and no route from the DMZ to the rack's private
LiteLLM gateway. The front end must therefore be reached without publishing
anything, and the answer backend must be a public API. Open WebUI also carried
a growing stack of exact-name branding patches, a database configurator, a
valve-encrypted filter, TLS-termination decisions, and signup administration
that existed only to serve one small team.

## Decision

Retire Open WebUI completely (service, image, branding patch, configurator,
mandatory filter file, published port, and data volume) and replace it with a
purpose-built Slack bot (`slack-bot/`) using **Socket Mode**: the NUC opens an
outbound WSS to `slack.com` with an app-level token, so no URL, port, or
inbound firewall rule is needed. The bot owns the mandatory
retrieve-before-generate pipeline previously implemented by the Open WebUI
inlet filter, calls the unchanged read-only Drive sidecar over the Compose
network, and calls **OpenCode Zen** free models directly
(`opencode.ai/zen/v1`, OpenAI-compatible), retiring the LiteLLM gateway.
(Amended 2026-12-08, unreleased `0.3.0`: the free `*-free` tier proved
unusable for external bot traffic — proxy-shaped calls were rate-limited to
the first attempt — so the same OpenAI-compatible call shape now targets the
team's self-hosted gateway endpoint via `LLM_BASE_URL`/`LLM_API_KEY`. The
decision to call an OpenAI-compatible API directly, retiring LiteLLM,
stands.)

Alternatives considered:

- **Native Slack/Google Drive connectors** (or a plain Events API app):
  neither can enforce mandatory retrieval before generation with the fixed
  read-only root, which is a binding project invariant, and the Events API
  would need an inbound HTTPS endpoint the DMZ will not provide.
- **Keeping Open WebUI behind a tunnel/relay**: adds a third-party hop and
  still leaves the branding/configurator glue in place.
- **Self-hosted runner or webhook-driven deploy**: either needs inbound
  access or a persistent listener; a systemd timer polling GitHub keeps the
  posture outbound-only (see ADR-0005's amendment).

## Consequences

- Socket Mode becomes the only user-facing transport; the frontend name
  `MHAB-SEARCH` and the exact-name branding exemption (ADR-0002) no longer
  apply. ADR-0002 is historical.
- The bot must own failure modes the filter inherited from the UI:
  free-tier 429 retry/backoff, per-thread concurrency, in-thread status
  edits, and a loopback health endpoint for Compose.
- Conversation memory comes from the Slack thread itself, so the front end is
  stateless; `open-webui-data` becomes cold data.
- Real Drive excerpts now also live in Slack message history; the team
  accepted this (and the OpenCode Zen free-tier terms) for the test phase.
- The poll-merge deploy with immutable `:main-<shortsha>` tags is the
  documented exception to "immutable release tags only" and is the smallest
  outbound-only replacement for a webhook deployer.
