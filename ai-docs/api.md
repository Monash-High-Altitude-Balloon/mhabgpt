# Drive sidecar API and CLI

The sidecar is an internal adapter, not a public API. Its consumer is the
Slack bot. In Compose it listens on `http://drive-search:8091` only inside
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
| `GET /health` | none | Configuration, authorization, and root-verification state |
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

## Streaming protocol

Streaming endpoints use `text/event-stream`. Each event has one JSON object in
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
