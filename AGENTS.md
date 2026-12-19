# Repository implementation rules

## Branches, environments and ownership (read first)

Two developers work in this repository. Follow these rules exactly; they are
explained in [ADR-0012](ai-docs/decisions/0012-single-production-branch.md),
[ADR-0009](ai-docs/decisions/0009-engine-owns-the-answer-pipeline.md) and,
for the environment rules that still stand,
[ADR-0008](ai-docs/decisions/0008-dev-branch-and-environments.md).

| Branch | Environment | How it deploys |
| --- | --- | --- |
| `main` | **Production** (MHAB NUC) | On every merge: by the host's poll timer where it is installed, otherwise by hand right after the merge |

`main` is the only long-lived branch, so a merged pull request is a production
change: verify it on the NUC (engine `/health`, one answer probe, bot `/health`,
and a real Slack reply when the change is user-visible) before closing the work.
Use a setting that defaults off when something must merge before it is enabled.

| Path | Owner (GitHub) | Others may change it |
| --- | --- | --- |
| `drive-search/` (the engine) | @wzha0190 | Only with the owner's review |
| `slack-bot/` | @alper-a1 | Only with the owner's review |
| `drive-search/src/mhab_drive_search/schemas.py` (the contract) | Both | Only with both reviews |
| `deploy/`, `.github/`, `AGENTS.md` | Both | Only with both reviews |

Exact commands:

```bash
# 1. Start work from main (use bot/<topic> for Slack bot work)
git fetch origin
git switch -c engine/<topic> origin/main

# 2. Open a pull request into main; merge it only after CI passes and the
#    other developer has approved it.
gh pr create --base main --fill
gh pr merge <number> --squash --delete-branch
```

A hotfix is the same flow with `hotfix/<topic>` branched from `origin/main`.
An optional second environment (for example R720 VM 85) may check out `main`
and run a bot with its own Slack app and gateway key; it is a host, not a
branch, and it never blocks a merge.

Never:

- push directly to `main`, force-push it, or delete it;
- merge into `main` without the other developer's approval, or use `--admin`;
- change a path you do not own without its owner's review;
- break the engine contract without both reviews (adding optional fields
  and new progress phases is allowed; consumers must ignore unknown ones);
- commit secrets, tokens, host names, addresses or other deployment
  identifiers; they belong only in the private files under `deploy/`;
- run a personal Slack bot with the dev or production Slack app tokens
  (Slack splits events across every connection of one app).

## Standards first

- Prefer documented Slack and OpenAI-compatible chat-completions features,
  official Google APIs, stable protocols, and maintained upstream companion
  projects before writing custom code.
- Do not reimplement authentication, synchronization, parsing, retrieval,
  storage, or tool protocols when an upstream component satisfies the project
  requirements.
- Keep custom glue to the smallest boundary needed to join supported systems.
- Before adding custom glue, document the requirement the standard option does
  not meet and why the exception is necessary.
- Remove custom glue when a maintained standard component later satisfies the
  same security, freshness, routing, and storage constraints.

## Google Drive retrieval constraints

- Google Drive is the source of truth; do not create a persistent local mirror
  or vector index unless the user explicitly changes that requirement.
- A small metadata-only index (IDs, names, paths, parent IDs, MIME types,
  timestamps, sizes and links) is permitted. It must use the Drive Changes API
  for freshness and must never contain descriptions, document bodies,
  extracted text, chunks, or embeddings.
- Access must remain read-only and fixed to the configured root folder.
- Every generated answer must retrieve before generation and fail closed;
  optional model tool calling is not sufficient.
- Prefer Google Drive API query semantics and standard information-retrieval
  techniques over document-specific rules or hard-coded answers.
- Never add write-capable Drive scopes or endpoints.
