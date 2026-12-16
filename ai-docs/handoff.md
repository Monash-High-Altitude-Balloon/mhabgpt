# Current handoff

Last updated: 2026-12-16 (Australia/Sydney). The status table below is the
2026-12-08 pass; the dated section at the top is current.

## 2026-12-16: single production branch (ADR-0012)

`dev` is deleted. PR #22 promoted its only undeployed content (#21, Slack math
images) to `main` as merge commit `16ad642`, approved by the second code owner,
and the branch and its protection were removed the same day. Work now branches
from `origin/main` and merges straight back into it; every merge publishes
`main-<shortsha>`. The NUC runs no poll timer (no `mhabgpt-deploy.timer` unit is
installed and anonymous package pulls are denied), so the deploy there is run by
hand with `deploy/scripts/build-local.sh`, as it was for `16ad642`. Dependabot
targets `main`, and CI push builds run on `main` only. A second environment is a
host, not a branch: R720 VM 85 (or any machine) may check out `main` with its own
Slack app and gateway key.

Outstanding for #21 on production: the Slack app still needs the `files:write`
bot scope plus a reinstall to upload formula images; until then answers show the
Unicode-text math fallback, which is readable.

## Status

| Item | State |
| --- | --- |
| Slack bot (`slack-bot/`) | Implemented: Socket Mode handler, ported retrieval pipeline, raw OpenAI-compatible LLM gateway client, Slack markdown-block answers, health endpoint, 43 tests |
| Open WebUI | Fully retired in `0.3.0` (service, image, customizations, volume, NPM) |
| Windows prototype | Removed in `0.3.0`; the project is Ubuntu-only |
| LiteLLM gateway | Sunset for this deployment; the model gateway is called directly |
| Compose and scripts | Two-service `deploy/compose.yaml`; preflight/smoke/backup updated; `auto-deploy.sh` + systemd units added |
| GitHub workflows | CI (both suites + both images), `publish-main.yml` (merge tags), `release.yml` (tag publish) |
| GitHub repository | `Monash-High-Altitude-Balloon/mhabgpt` (public) |
| Documentation | Rewritten for the Slack-first, outbound-only architecture; ADR-0006 recorded |
| MHAB NUC deployment | Slack bot accepted on the NUC (PR #3 tested from the branch); switch the checkout back to `main`, then the poll-merge deployer takes over |
| Release | `0.3.0` merged to `main` (`v0.3.0` tagged, GHCR `:v0.3.0` published, GitHub release created) |

## Current pinned versions

- Python base for both images: `python:3.11-slim-bookworm`
- Models: env-configurable gateway ids (`qwen-flash-next` default for
  planner and answer), called by the engine through the team's self-hosted
  OpenAI-compatible gateway (`MHAB_LLM_BASE_URL`, pre-paid key) until a
  NUC-resident local LLM replaces it
- Deployment model: two stateless containers on one Ubuntu 24.04 NUC; the
  sidecar volumes are the only durable state

## Security invariants

- Google Drive remains the source of truth.
- OAuth scope is exactly `drive.readonly` and the root folder is fixed server-side.
- The metadata index contains no descriptions, bodies, chunks, or embeddings.
- Every answered Slack question retrieves before generation and fails closed.
- Nothing is published on the NUC; all connections (Slack, LLM gateway,
  Google, GitHub, GHCR) are outbound 443.
- Runtime secrets, caches, logs, and backups remain outside Git.

## Next actions

0. Adopt the `dev`/`main` workflow and code ownership (ADR-0008, ADR-0009,
   tracking issue #11): engine `/answer/stream` on `dev`, then the Slack bot
   switches to it, then a reviewed promotion to `main`.
1. Switch the NUC checkout back to `main` (it was parked on the PR branch
   for testing) and let the poll-merge timer deploy `main-24355e5`; confirm
   one smoke + mention round-trip on the published images.
2. Exercise backup restore on a scratch host (restore still untested).
3. Confirm the DMZ VLAN's device-side acceptance so the DMZ posture is
   formally APPLIED.
4. Start the `0.4.0` Drive mirror + agentic-grep overhaul (plan approved,
   implementation now unblocked); record ADR-0007 for the mirror-rule
   relaxation.
5. Build a larger representative question set and re-measure retrieval hits
   and latency after any retrieval or model change.

## Known limitations

- No Docker on this workspace: GitHub CI confirms both images build on
  Ubuntu 24.04; live Compose behavior requires the NUC.
- Gateway model ids may be renamed upstream; ids are env-configurable and
  the bot fails with a friendly error, not silence.
- The gateway is a pre-paid $100 USD key from the team's self-hosted
  endpoint; its upstream blips (HTTP 500) are covered by the retry policy,
  but the acceptance run measures real latency. A NUC-resident local LLM
  is the eventual replacement.
- Slack message history holds real-data excerpts (accepted test-phase TOS).
- Python 3.11 remains supported, but `google.api_core` warns that new releases
  will drop it after 2027-10-24. Validate and adopt Python 3.12 before then.
- Modification time indicates recency, not organisational approval.
