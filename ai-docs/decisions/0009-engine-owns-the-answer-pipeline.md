# ADR-0009: The engine owns the answer pipeline; the Slack bot is an adapter

- Status: Accepted
- Date: 2026-12-08
- Implementation: step 1 in #13; steps 2 and 3 together in the bot switch PR

## Context

In `0.3.0` the engine (`drive-search/`) only retrieves. The Slack bot runs the
whole pipeline itself: candidate shortlist, planner model call, selected
retrieval, and answer model call (`slack-bot/src/mhab_slack_bot/pipeline.py`
and `llm.py`). Answer quality therefore depends on both codebases, the two
developers edit each other's code to tune retrieval, and the Slack bot holds
the model gateway key.

## Decision

The engine exposes the complete grounded-answer pipeline as one endpoint,
`POST /answer/stream`, documented in `ai-docs/api.md` with the engine change. It takes the
conversation messages and streams Server-Sent Events: `progress` snapshots
(at least every 10 seconds), then exactly one `answer` (Markdown plus the
retrieved sources and notices) or one `error` with a stable `code`.

| Engine (`drive-search/`) owns | Slack bot (`slack-bot/`) owns |
| --- | --- |
| Drive index, search, ranking, extraction | Socket Mode, event filtering, allowlists |
| Planner and answer model calls, prompts, history trimming | Per-thread locking and reading thread history |
| Citations and the fail-closed rule | The status message and rendering progress |
| The Drive token and the model gateway key | Rendering answers as Slack blocks, user-facing error text |

Rules:

- The contract lives in `drive-search/src/mhab_drive_search/schemas.py`.
  Adding optional fields, progress phases or error codes needs no
  coordination; consumers ignore what they do not know. Anything else needs
  both developers' review.
- Fail closed on both sides: the engine never answers without retrieval, and
  the bot posts an error, never a reply of its own, when the engine is
  unreachable or the stream ends without `answer`.

Migration (expand, switch, contract):

1. The engine adds `/answer/stream`; the existing retrieval endpoints stay.
2. The Slack bot switches to `/answer/stream`.
3. The Slack bot removes `pipeline.py`, `llm.py` and its model settings; the
   engine holds the only model key.

## Consequences

- Each developer changes answer quality or Slack behaviour without editing
  the other's code.
- The engine needs outbound access to the model gateway. In Compose it already
  shares the unpublished, non-internal `retrieval` network with the bot.
- Until step 3, two copies of the pipeline exist; fixes to pipeline behaviour
  go to the engine.
- The low-level retrieval endpoints remain for diagnostics and tests.
