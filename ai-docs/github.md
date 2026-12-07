# GitHub repository and release workflow

## Repository status and setup

The repository is `Monash-High-Altitude-Balloon/mhabgpt` (public), with `main`
as its default branch. Deployment identifiers (Drive folder IDs, host names,
model aliases, account names) and credentials belong only in the private files
listed below. CI runs a gitleaks secret scan over the full history on every
push and pull request.

For a replacement or migrated repository, use `main` as the initial branch. Before every push, inspect `git status` and
confirm that no live file under
`backend/`, `deploy/secrets/`, or `backups/` is staged and that `.env`, OAuth
JSON, token, key, and database files are absent.

The GitHub setup requires only:

1. The GitHub owner or organisation name.
2. The desired repository name (recommended: `mhabgpt`).
3. A browser login by the repository owner.
4. A decision about which GitHub users or teams, if any, receive access.

Do not provide a password, one-time code, personal access token, Google OAuth
credential, or production secret to the maintainer or commit it to Git.

## Included automation

`.github/workflows/ci.yml` runs the Linux test suite, compiles Python sources,
and builds both container images for every pull request and `main` push.

`.github/workflows/release.yml` runs only for `v*` tags. It first checks that
the tag equals `v` plus the root `VERSION` and that `CHANGELOG.md` has that
version's section, then uses GitHub's short-lived `GITHUB_TOKEN` to publish:

```text
ghcr.io/<owner>/mhabgpt-open-webui:<tag>
ghcr.io/<owner>/mhabgpt-drive-search:<tag>
```

Finally it creates the GitHub release `MHAB-GPT vX.Y.Z` with the changelog
section as its notes. No custom GitHub secret or long-lived registry token is
needed for publishing.
Package visibility should remain private. A server pulling private packages
needs a narrowly scoped read-only GitHub credential stored by Docker on that
server; it must never enter this repository.

Dependabot opens monthly update pull requests for GitHub Actions, Python, and
Docker dependencies. These are proposals, not automatic production releases.

## Versioning

MHAB-GPT uses [Semantic Versioning](https://semver.org/). The root `VERSION`
file is the single source of the current version:

- `drive-search/pyproject.toml` carries the same version (a test enforces it);
- the Open WebUI image ships `VERSION`, and the configurator names the preset
  `MHAB-GPT vX.Y.Z`, which users see in the model list;
- the release tag is `vX.Y.Z`; the release workflow refuses any other tag.

Bump MAJOR for incompatible deployment or configuration changes, MINOR for new
capabilities, and PATCH for fixes. To prepare a release, update `VERSION`,
`drive-search/pyproject.toml` and a dated `CHANGELOG.md` section in one
commit, merge it with CI passing, then tag that commit.

## Release and promotion

1. Create a branch and make code plus documentation changes together.
2. Open a pull request and require CI to pass.
3. Merge to `main` and deploy a candidate to staging.
4. Complete the acceptance checklist in `deployment.md`.
5. Create a signed or annotated release tag `vX.Y.Z` matching `VERSION`
   (for example `git tag -a v0.2.0 -m "MHAB-GPT v0.2.0"`) and push it.
6. Wait for the GHCR images and the GitHub release to publish successfully.
7. Set `IMAGE_TAG=v0.2.0` on staging and run `scripts/deploy-release.sh`.
8. Back up production, set the same immutable tag, and deploy it.
9. Record staging/production versions and results in `handoff.md`.

Production does not build source and does not deploy `latest`. Rollback selects
the previous image tag and restores the matching pre-upgrade data backup when
an upstream database migration is not backward-compatible.

## Branch protection

After the first successful push, protect `main` with:

- pull requests required before merge;
- the CI jobs required;
- stale approvals dismissed after new commits;
- force pushes and branch deletion disabled;
- at least one reviewer when another maintainer is available.

For a single-maintainer prototype, requiring a pull request can be relaxed,
but required CI and disabled force pushes should remain.

Also keep GitHub secret scanning, push protection, and private vulnerability
reporting enabled. These complement, but do not replace, local diff review and
the procedures in [Security](security.md).
