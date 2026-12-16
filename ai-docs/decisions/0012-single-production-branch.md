# ADR-0012: One production branch; `dev` is retired

- Status: Accepted
- Date: 2026-12-16
- Deciders: @wzha0190
- Supersedes: the branch and promotion model of
  [ADR-0008](0008-dev-branch-and-environments.md). Its environment rules stay:
  one Slack app per environment, that environment's own gateway key, and code
  ownership in `.github/CODEOWNERS`.

## Context

ADR-0008 added `dev` on 2026-12-08 because two developers were working in
parallel with nothing tested between a pull request and production. Eight days
later the staging step cost more than it returned:

- #21 (Slack math images) merged into `dev` on 2026-12-12 and sat undeployed for
  four days, so production users kept the raw-LaTeX answers that #21 fixed.
- Two history-sync pull requests (#16, #18) existed only to keep the branches
  aligned, and promotion itself waited on review (#22).
- The development host (R720 VM 85) was powered off with a stale model name, so
  the "tested on the development host" gate had not actually run; production was
  the only place the service lived.
- Production downtime on 2026-12-15/16 (expired Drive token) needed a fix on the
  machine that answers users, not on a staging branch.

## Decision

- `main` is the only long-lived branch and it is production. Feature branches
  (`engine/<topic>`, `bot/<topic>`, `hotfix/<topic>`) branch from `origin/main`
  and return to it by pull request: CI green plus one approving review from the
  other developer, squash for features.
- Every merge to `main` publishes `main-<shortsha>` images, and a host that
  installs the repository's poll timer (`deploy/systemd/mhabgpt-deploy.timer`)
  deploys them within minutes, so a merged pull request **is** a production
  change. The MHAB NUC does not install that timer today (no unit present, and
  anonymous package pulls are denied), so a merge there is deployed by hand with
  `deploy/scripts/build-local.sh`. Either way, verify on the host through its
  normal client path (engine `/health`, one answer probe, bot `/health`, and a
  real Slack reply when the change is user-visible) before the work is closed.
- Changes that must merge before they are enabled use a setting that defaults
  off, the pattern ADR-0010 already uses (`SLACK_CONTEXT_ENABLED=false`).
- An optional second environment is a **host, not a branch**: R720 VM 85 or any
  other machine may check out `main` and run a bot with its own Slack app and
  gateway key. It never blocks a merge.
- `.github/workflows/ci.yml` pushes run on `main` only; Dependabot targets the
  default branch. The `dev` branch and its protection are removed after PR #22
  promoted the last `dev` content to `main`.

## Consequences

- One review is now the whole gate between a pull request and production, so the
  contract rule matters more: a change to `schemas.py` still needs both owners.
- No promotion pull requests, no sync pull requests, no second branch to keep
  current, and no fix that exists only on a branch users do not run.
- A half-finished feature cannot be tested in production by default; it either
  lands behind an off-by-default setting or stays on its branch.
- The single-developer case is unchanged from ADR-0008: if the other owner is
  unavailable, the remaining one changes branch protection deliberately, records
  why in `handoff.md`, and restores it afterwards.

## Alternatives considered

- **Keep `dev` and deploy it properly.** Rejected: it needs a second running
  environment plus a reviewer for every change, which is what stalled #21 and
  #22 in practice.
- **Trunk-based with direct pushes to `main`.** Rejected: branch protection
  applies to administrators and the review is the only remaining safety gate.
