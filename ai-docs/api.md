# Engine (Drive sidecar) API and CLI

The engine is an internal service, not a public API. Its consumer is the
Slack bot. Its main endpoint is [`POST /answer/stream`](#answer-stream), the
complete grounded-answer pipeline
([ADR-0009](decisions/0009-engine-owns-the-answer-pipeline.md)); the
retrieval endpoints remain for diagnostics and tests. In Compose it listens on `http://drive-search:8091` only inside
the unpublished `retrieval` network; local development runs it on
`http://127.0.0.1:8091`. Never publish port 8091.

## Authentication and scope

`GET /health` is unauthenticated and returns operational state only. Every
retrieval endpoint requires:

```text
Authorization: Bearer <MHAB_DRIVE_SERVICE_TOKEN>
```

The token must contain at least 32 characters. Comparison is constant-time.
The server, not the request, owns the fixed Drive root and the exact
`drive.readonly` OAuth scope.

## Endpoints

| Method and path | Request | Result |
| --- | --- | --- |
| `GET /health` | none | Configuration, authorization, root verification, version, `answer_configured` |
| `POST /answer/stream` | `AnswerRequest` | Grounded answer as SSE: progress, then one `answer` or `error` |
| `POST /retrieve` | `RetrieveRequest` | Compatibility full-text search and bounded evidence |
| `POST /retrieve/stream` | `RetrieveRequest` | Same operation as Server-Sent Events |
| `POST /candidates` | `CandidateRequest` | Current metadata shortlist for planning |
| `POST /candidates/stream` | `CandidateRequest` | Candidate refresh/search as SSE |
| `POST /retrieve/selected` | `SelectedRetrieveRequest` | Validates and retrieves selected in-scope files |
| `POST /retrieve/selected/stream` | `SelectedRetrieveRequest` | Selected retrieval as SSE |

### Retrieve request

```json
{
  "query": "question to answer from current Drive evidence"
}
```

`query` is 2-4,000 characters. A response contains the normalized query,
search timestamp, fixed root ID, sources, estimated evidence tokens, and
notices. Each source contains its Drive file ID, title, modification time, MIME
type, Drive URL, freshness note, and ranked passages.

### Candidate request

```json
{
  "queries": ["primary terms", "optional expansion"],
  "limit": 50,
  "exclude_file_ids": []
}
```

One to six non-empty queries are accepted. `limit` is 10-100 and exclusions are
bounded to 50 IDs. The response reports index counts and metadata candidates;
it contains no document body.

### Selected retrieval request

```json
{
  "query": "question to answer",
  "file_ids": ["validated-candidate-id"]
}
```

One to ten IDs are accepted. Every ID is revalidated as a supported file below
the fixed root before download. An older apparent version may be replaced with
the newest same-folder version.

## Answer stream

`POST /answer/stream` runs the whole pipeline: candidate shortlist, planner
model call, selected retrieval (one bounded follow-up round), then the answer
model call with the evidence. The schemas are in
`drive-search/src/mhab_drive_search/schemas.py`; that file is the contract
between the engine and the Slack bot (both developers review changes).

Request (the engine trims history to `MHAB_LLM_MAX_HISTORY_TOKENS`; the last
`user` message is the question):

```json
{
  "messages": [
    {"role": "user", "content": "What fill mass did the last flight use?"},
    {"role": "assistant", "content": "..."},
    {"role": "user", "content": "And the one before?"}
  ],
  "context": [
    {"author": "Priya", "text": "we need a new payload door gasket"}
  ],
  "search": [
    {"author": "Sam", "channel": "payload-log", "text": "we standardized on the Viton gasket"}
  ]
}
```

One to 100 messages; `role` is `user` or `assistant`; `content` is 1-20,000
characters. `context` is optional (an adapter that omits it gets the behaviour
of before [ADR-0010](decisions/0010-slack-channel-context-with-bot-token.md)):
recent messages from the asking Slack channel, oldest first, at most 50 entries
of `author` (1-80) and `text` (1-4,000). The engine renders it as one untrusted
background system message inside `MHAB_LLM_CONTEXT_TOKEN_BUDGET`, dropping the
oldest entries first. `search` is also optional (before
[ADR-0013](decisions/0013-slack-message-search.md) behaviour when omitted):
Slack messages found by searching with the question, most relevant first, at most 20
entries of `author` (1-80), `channel` (1-80) and `text` (1-4,000), rendered as
a second untrusted background message inside `MHAB_LLM_SEARCH_TOKEN_BUDGET`.
Neither is ever a source: `sources[]` always comes from Drive. Response: `text/event-stream`, one JSON object per `data:` line.

| Event | Fields | When |
| --- | --- | --- |
| `progress` | `phase`, `elapsed_seconds`, plus phase counts (`candidate_files`, `indexed_files`, `parsed_files`, `total_files`, `current_file`, `sources`, ...) | First event, on every change, and at least every 10 seconds |
| `answer` | `markdown`, `searched_at`, `sources[]` (`title`, `url`, `modified_time`), `notices[]` | Exactly once on success; the stream then ends |
| `error` | `code`, `detail` (and `retries` for model errors) | Exactly once on failure; the stream then ends |

Phases: `starting`, the retrieval phases below (`metadata_index`,
`metadata_changes`, `candidate_search`, `content_search`, `parsing`,
`complete`), `llm_planning`, and `answering`. New phases may be added;
consumers must ignore phases and fields they do not know.

| `code` | Meaning | Consumer should |
| --- | --- | --- |
| `not_configured` | No model gateway configured on the engine | Show a configuration error |
| `bad_request` | No user question in the messages | Ask for a question |
| `retrieval_unavailable` | Drive retrieval failed; nothing was generated | Show a retrieval error, never answer |
| `model_busy` | Gateway rate-limited or unavailable after retries | Ask to retry later |
| `model_error` | Gateway rejected the request or replied malformed | Show a generic error |
| `internal_error` | Unexpected engine failure | Show a generic error |

Fail closed: the engine never generates without retrieval, and a stream that
ends without `answer` is a failure. Try it with `curl`:

```bash
curl -N -H "Authorization: Bearer $MHAB_DRIVE_SERVICE_TOKEN" \
  -H 'Content-Type: application/json' \
  -d '{"messages":[{"role":"user","content":"Where is the launch checklist?"}]}' \
  http://127.0.0.1:8091/answer/stream
```

In Compose, run it inside the network, for example
`docker compose exec drive-search python -c ...`; port 8091 is never published.

## Streaming protocol

The retrieval streaming endpoints use `text/event-stream`. Each event has one JSON object in
its `data` field:

```text
data: {"type":"progress","phase":"candidate_search"}

data: {"type":"result","data":{...}}
```

The final event is exactly one `result` or `error`. Response headers disable
proxy buffering and caching. The Slack bot consumes these phases to edit its
in-thread status message, then reads the final event as the retrieval result.

## Status and error behavior

| Status | Meaning |
| --- | --- |
| `200` | Successful JSON response or established SSE stream |
| `400` | Empty queries, invalid selection, or out-of-scope file ID |
| `401` | Missing or incorrect service bearer token |
| `422` | Request violates schema length or range constraints |
| `502` | Google Drive access or download failure |
| `503` | Missing configuration, missing authorization, or refresh failure |

Streaming failures are encoded as the final SSE `error` event with a
`status_code` field. Unexpected exceptions return only `retrieval failed`; they
do not expose credentials or internal exception details.

## Health states

`/health` returns one of:

- `configuration_required`: OAuth client or service token is missing.
- `authorization_required`: no OAuth token exists.
- `verification_pending`: credentials exist; the root has not yet been checked.
- `ready`: authorization and the fixed root have been verified.

## CLI

Run commands with `python -m mhab_drive_search <command>`:

| Command | Purpose |
| --- | --- |
| `init-config` | Create a private local config with a generated service token |
| `authorize` | Complete installed-app OAuth for exact `drive.readonly` |
| `verify` | Validate credentials, fixed root, and descendant discovery |
| `serve` | Start the FastAPI/Uvicorn sidecar |
| `generate-token` | Print a new random service token for secure placement |

`authorize` also supports `--headless`, `--oauth-host`, and `--oauth-port` for
the documented SSH-tunnel workflow.

## Slack bot health endpoint

The bot exposes its own unauthenticated loopback endpoint for the Compose
healthcheck:

`GET http://127.0.0.1:8092/health`

```json
{
  "status": "ok",
  "websocket_connected": true,
  "drive_service_ok": true,
  "last_answer_at": "2026-12-07T09:30:00+00:00"
}
```

`status` is `ok` only when both components are healthy; otherwise `degraded`
with HTTP 503. The bot stores no conversation state: thread history is
re-read from Slack for every request.
