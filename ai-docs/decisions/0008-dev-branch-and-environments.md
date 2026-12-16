# ADR-0008: `dev` branch, development environment and promotion to production

- Status: Accepted for the environments; **branch and promotion model superseded
  by [ADR-0012](0012-single-production-branch.md) on 2026-12-16** (`dev` deleted)
- Date: 2026-12-08

## Context

Every merge to `main` deploys to production: `publish-main.yml` publishes
`main-<shortsha>` images and the NUC's `auto-deploy.sh` timer deploys them
within minutes. Two developers now work in parallel (one on the engine, one on
the Slack bot), and until now nothing was tested between a pull request and
production. Dependabot also opened pull requests straight against `main`.

## Decision

- `main` stays the production branch. `auto-deploy.sh` can follow another
  branch (`MHAB_DEPLOY_BRANCH`), but it pulls `main-<shortsha>` images, which
  only `publish-main.yml` builds; renaming production would change both for no
  benefit.
- `dev` is the integration branch. Feature branches (`engine/<topic>`,
  `bot/<topic>`) merge into `dev` after CI passes, and `dev` deploys by hand
  to a development host. That host does not run the auto-deploy timer and
  builds its images locally (`deploy/scripts/build-local.sh`).
- Promotion is a pull request from `dev` to `main`, approved by the other
  developer and merged with a **merge commit** so both branches keep one
  history. Hotfixes branch from `main` and are synced back into `dev` the
  same way.
- The development environment uses its **own Slack app**. Slack delivers each
  event of one app to any of its open Socket Mode connections
  ([Slack: using multiple connections](https://docs.slack.dev/apis/events-api/using-socket-mode/)),
  so sharing tokens between environments would answer users with random code.
  It also uses its own gateway key, allowlisted to one private test channel.
- `main` requires all CI jobs, one approving review including a code owner,
  and applies to administrators. `dev` requires a pull request and CI.
  Dependabot targets `dev`. Code ownership is in `.github/CODEOWNERS`.

The binding, step-by-step rules for people and agents are in `AGENTS.md`.

## Consequences

- No change reaches production without CI, a test on the development host,
  and the other developer's approval; `--admin` merges are no longer used.
- A single developer cannot release alone. If one developer is unavailable,
  the other changes branch protection deliberately and records why.
- The development bot reads the same fixed Drive root as production, so real
  excerpts appear in the development channel's history.
- Both environments use the same model gateway until a NUC-local model exists.
