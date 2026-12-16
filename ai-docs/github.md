# GitHub repository and release workflow

## Repository status and setup

The repository is `Monash-High-Altitude-Balloon/mhabgpt` (public), with `main`
as its default branch. Deployment identifiers (Drive folder IDs, host names,
model aliases, account names) and credentials belong only in the private files
listed below. CI runs a gitleaks secret scan over the full history on every
push and pull request.

For a replacement or migrated repository, use `main` as the initial branch.
Before every push, inspect `git status` and confirm that no live file under
`deploy/secrets/` or `backups/` is staged and that `.env`, OAuth JSON, token,
key, and database files are absent.

The GitHub setup requires only:

1. The GitHub owner or organisation name.
2. The desired repository name (recommended: `mhabgpt`).
3. A browser login by the repository owner.
4. A decision about which GitHub users or teams, if any, receive access.

Do not provide a password, one-time code, personal access token, Google OAuth
credential, or production secret to the maintainer or commit it to Git.

## Included automation

`.github/workflows/ci.yml` runs the sidecar and Slack bot test suites,
compiles Python sources, and builds both container images for every pull
request and every push to `main`.

`.github/workflows/publish-main.yml` runs on every merge to `main` and
publishes, for both images, the moving `main` tag plus an immutable
`main-<shortsha>` tag (7-character SHA, identical to what
`auto-deploy.sh` computes). Publish jobs are never cancelled mid-flight: the
SHA the NUC poller decides to deploy must always exist in GHCR. This is the
documented exception to "immutable release tags only" during the test phase.

`.github/workflows/release.yml` runs only for `v*` tags. It first checks that
the tag equals `v` plus the root `VERSION` and that `CHANGELOG.md` has that
version's section, then uses GitHub's short-lived `GITHUB_TOKEN` to publish:

```text
ghcr.io/<owner>/mhabgpt-slack-bot:<tag>
ghcr.io/<owner>/mhabgpt-drive-search:<tag>
```

Finally it creates the GitHub release `MHAB-GPT vX.Y.Z` with the changelog
section as its notes. No custom GitHub secret or long-lived registry token is
needed for publishing.
Package visibility should remain private. A server pulling private packages
needs a narrowly scoped read-only GitHub credential (fine-grained,
`Contents: read` + `Packages: read`) stored by Docker on that server; it must
never enter this repository.

Dependabot opens monthly update pull requests for GitHub Actions, Python, and
Docker dependencies against the default branch (`main`). These are proposals,
not automatic production releases: each still needs a review, and merging one
deploys it.

## Versioning

MHAB-GPT uses [Semantic Versioning](https://semver.org/). The root `VERSION`
file is the single source of the current version:

- `drive-search/pyproject.toml` and `slack-bot/pyproject.toml` carry the same
  version (a test enforces both);
- the Slack bot reports the same version at startup metadata and is tagged
  from it;
- the release tag is `vX.Y.Z`; the release workflow refuses any other tag.

Bump MAJOR for incompatible deployment or configuration changes, MINOR for new
capabilities, and PATCH for fixes. To prepare a release, update `VERSION`,
both `pyproject.toml` files and a dated `CHANGELOG.md` section in one
commit, merge it with CI passing, then tag that commit.

## Branches and releases

The rules for people and agents, with exact commands, are in the repository
`AGENTS.md`; the reasoning is in
[ADR-0012](decisions/0012-single-production-branch.md), which retired the `dev`
integration branch of ADR-0008.

| Branch | Environment | Deploys |
| --- | --- | --- |
| `engine/<topic>`, `bot/<topic>`, `hotfix/<topic>` | None (CI only) | Never |
| `main` | Production (MHAB NUC) | On the host: `main-<shortsha>` is published on every merge, and a host with `deploy/systemd/mhabgpt-deploy.timer` installs it within minutes. The MHAB NUC runs no such timer today, so deploys there are manual (`deploy/scripts/build-local.sh`) |

Normal flow:

1. Branch from `origin/main`, make code plus documentation changes together.
2. Open a pull request into `main`. The other developer reviews and approves
   it; merge (squash is fine) once CI passes.
3. Deploy the merge commit (by the timer where it is installed, otherwise by
   hand). Both paths run the smoke test and roll back to the last good images
   if health or smoke checks fail.
4. Verify on the NUC (engine `/health`, one answer probe, bot `/health`, and a
   real Slack reply when the change is user-visible) and complete the
   acceptance checklist in `deployment.md`.

Hotfix: the same flow, branched from `origin/main` as `hotfix/<topic>`.

An optional second environment (for example R720 VM 85) checks out `main` and
runs its own Slack app and gateway key; it is a host, not a branch.

Pinned release (optional):

1. Bump `VERSION`, both `pyproject.toml` files, both `__init__.py` versions
   and add a dated `CHANGELOG.md` section, through the normal flow.
2. Create an annotated tag `vX.Y.Z` matching `VERSION` on that `main` commit
   (for example `git tag -a v0.3.0 -m "MHAB-GPT v0.3.0"`) and push it.
3. Wait for the GHCR images and the GitHub release to publish successfully.
4. Optionally set `IMAGE_TAG=vX.Y.Z` on the host and run
   `scripts/deploy-release.sh` (the poller otherwise keeps following main).
5. Record the host version and results in `handoff.md`.

Production does not build source and does not deploy `latest`. Rollback selects
the previous image tag; the poller additionally rolls back automatically when
a merge deploy fails health or smoke checks.

## Branch protection

`main`:

- pull request required, with one approving review and code-owner review
  (`.github/CODEOWNERS`); stale approvals dismissed after new commits;
- required checks: `secret-scan`, `sidecar-tests`, `slack-bot-tests`,
  `container-builds` (the poller treats origin/main HEAD as deployable, so
  CI is its gate);
- enforced for administrators; force pushes and deletion disabled.

If one developer is unavailable for a long period, the other may relax the
`main` review requirement deliberately, records why in `handoff.md`, and
restores it afterwards.

Also keep GitHub secret scanning, push protection, and private vulnerability
reporting enabled. These complement, but do not replace, local diff review and
the procedures in [Security](security.md).
