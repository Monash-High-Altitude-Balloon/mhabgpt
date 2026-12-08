# Google Drive search integration

## Purpose and status

This integration makes the specified MHAB Google Drive folder the live source
for MHAB-GPT answers. Every qualifying Slack question is searched against
Drive before it reaches the language model. Results cite the source title,
Drive modification time, and a direct Drive link.

The integration is active. It uses the authorized personal Google account with
exactly `drive.readonly`. The Slack bot enforces retrieval on every answered
event; there is no model-selected tool path and no bypass.

| Setting | Required value |
| --- | --- |
| Root folder | `MHAB_DRIVE_ROOT_FOLDER_ID` in the private configuration (never committed) |
| Authorization | Personal Google account that can view the folder |
| OAuth scope | `https://www.googleapis.com/auth/drive.readonly` only |
| Sidecar address | Compose: `http://drive-search:8091`; local development: `http://127.0.0.1:8091` |
| Model gateway | OpenAI-compatible chat completions, called by the engine (`MHAB_LLM_BASE_URL`, `MHAB_LLM_PLANNER_MODEL`, `MHAB_LLM_ANSWER_MODEL`) |
| Persistent content index | None; metadata-only SQLite/FTS5 index |
| Separate summarization model | Not required |

## Design

```text
Slack event -> Slack bot pipeline
                 |
                 v
   sidecar metadata index + Drive Changes
                 |
      lexical/fuzzy top 50 (SSE progress -> status message)
                 |
                 v
     Gateway planner selects IDs + search terms
                 |
       server validates fixed-root IDs
                 |
       parse at most 5 files in memory
                 |
                 v
    bounded passages + current source metadata
                 |
                 v
     Gateway answer model with citations
```

The sidecar is a purpose-built read-only adapter, not a general Google API
proxy. The root folder is server configuration and cannot be supplied by the
model or by a request. There are no endpoints or code paths for creating,
editing, copying, moving, sharing, or deleting Drive items.

This is hierarchical federated retrieval rather than conventional persistent
RAG. It keeps a small metadata-only SQLite/FTS5 index, temporarily extracts a
few selected files in memory, and discards their content after the request. It
does not create local embeddings, a vector database, or a Drive content mirror.

## Request flow

1. The bot resolves the Slack thread into a bounded history and takes the new
   question.
2. It calls the streaming sidecar endpoints. Standard Server-Sent Events
   report metadata indexing/changes, shortlist counts, planning, and
   `parsed/total` files; the bot edits its in-thread status message from them
   (a 10-second heartbeat covers quiet phases).
3. On first use, the sidecar recursively enumerates the fixed root into a local
   metadata index containing only file ID, title, folder path, MIME type,
   modification time, size, parent ID, and link. No description or body text is
   stored.
4. Before each shortlist and selected retrieval, the sidecar applies the Google
   Drive Changes feed. File edits, additions, moves, and deletions are reflected
   incrementally. A folder topology change triggers a safe scoped rebuild.
5. SQLite FTS5, token overlap, fuzzy name/path matching, and recency rank the
   metadata. In parallel, Google Drive's own full-text index is queried with
   `fullText contains` (one all-terms and one any-term search per query,
   account-wide, retried on transient errors). Content hits are kept only if
   the file is a supported item in the metadata index beneath the fixed root,
   and are merged into the shortlist with a rank-decayed boost. This finds
   names, part numbers and other text inside documents whose titles do not
   match, without storing any content locally. At most 50 candidate files
   result; unsupported, trashed and `~$` lock files are excluded.
6. The planner model receives only the question and candidate metadata. It
   returns structured JSON containing normalized search queries and at most
   five file IDs, with `reasoning_effort=none` (`PLANNER_REASONING_EFFORT`):
   with reasoning enabled, the 500-token output budget can be consumed before
   the JSON, silently forcing the fallback order.
7. Expanded terms are used for one new metadata shortlist. If that adds files,
   the planner selects again from the improved shortlist.
8. The sidecar rejects every selected ID that is not a supported file in the
   metadata index beneath the fixed root. The planner cannot widen access
   scope.
9. At most five validated files are downloaded to memory and parsed,
   concurrently (four workers, each with its own Drive client because httplib2
   is not thread-safe). Parsed text is kept in a bounded in-memory cache keyed
   by file ID and `modifiedTime`, so an edited file is always fetched again and
   nothing is written to disk. Apparent versions in the same folder are grouped
   by normalized name and the greatest Drive `modifiedTime` is selected even if
   the planner chose an older ID.
10. Text is temporarily chunked and ranked. At most eight passages within an
    8,000-token evidence budget are returned with source metadata.
11. If the first selected set yields no extractable evidence, the bot performs
    exactly one additional bounded retrieval round using unselected shortlist
    candidates. There is no unbounded agent loop.
12. The bot injects the evidence as an untrusted system message and the answer
    model synthesizes the reply and citations at `reasoning_effort=low`
    (`ANSWER_REASONING_EFFORT`).

Retrieval is fail-closed: if authorization, Drive, or the sidecar is
unavailable, the bot posts a visible error instead of an apparently grounded
but unsearched answer. If the planner call itself fails or returns malformed
JSON, the bot deterministically uses the highest-ranked shortlist candidates;
mandatory retrieval is never skipped.

## Freshness and authority

The implementation defines "most up to date" as the accessible apparent
version having the latest Drive `modifiedTime` at search time. It also penalizes
names containing markers such as `archive`, `obsolete`, or `superseded`.

This rule is deterministic but not equivalent to organisational approval. A
recently edited draft can be newer than an approved policy. If the Drive has an
authoritative convention such as an `Approved` folder, a status property, or a
document register, that convention should be implemented as a higher-priority
rule. Until then, the answer must expose modification dates and report
unresolved conflicts rather than claiming approval.

## Context management

Whole documents are never sent to the model. Defaults are:

| Context component | Limit |
| --- | ---: |
| Retained thread history | 6,000 estimated tokens |
| Fresh Drive evidence | 8,000 estimated tokens |
| Retrieved documents | 5 |
| Retrieved passages | 8 |
| Typical passage | 700 estimated tokens |

Token estimates conservatively use approximately four characters per token.
The model also needs room for its system prompt and response, so a model
context window of at least 32,000 tokens is recommended. Old evidence is never
accumulated: each request retrieves again.

A separate summarization model is intentionally absent. The answer model
receives the bounded evidence directly. Staged summarization is only warranted
if measured answer quality or unusually broad reports require it.

## Supported content

| Source type | In-memory representation |
| --- | --- |
| Google Docs | Plain-text export |
| Google Sheets | XLSX export and cell text; above Google's export limit, every grid tab through the Sheets API (first tab as CSV, with a notice, if that API is unavailable) |
| Google Slides | PPTX export and slide text; above Google's export limit, plain-text export |
| PDF | Embedded text |
| DOCX | Paragraph and table text |
| XLSX | Sheet and cell text |
| PPTX | Slide text |
| Plain text, CSV, TSV, HTML, JSON, RTF | Decoded text |

Image-only PDFs and images are not OCR'd. Password-protected files, files whose
owners disable download, and unsupported formats are reported as unavailable.
The default per-file transfer limit is 20 MiB. For Google Docs, Sheets and
Slides it applies to the exported text or file, not to Drive's stored size,
which includes embedded images. Google refuses exports above its own limit
(`exportSizeLimitExceeded`, about 10 MB), hence the fallbacks above.

## Google Cloud preparation

1. Create a dedicated Google Cloud project.
2. Enable **Google Drive API** and **Google Sheets API**. The Sheets API is
   used only to read large spreadsheets and accepts the same `drive.readonly`
   scope; no additional scope is requested.
3. Configure the OAuth consent screen. Use **Internal** only when the account
   is in the same managed Google Workspace organisation; otherwise use
   **External** and add the personal account as a test user while configuring.
4. Create an OAuth client with application type **Desktop app**.
5. Download its JSON file to a private location outside this repository
   (`deploy/secrets/google-oauth-client.json` on the Slack host).
6. Do not add any scope other than
   `https://www.googleapis.com/auth/drive.readonly`.

Google may expire refresh tokens for an external consent application left in
Testing status. If unattended operation repeatedly loses authorization, review
the consent application's publication and verification requirements rather
than adding broader scopes.

Official references:

- <https://developers.google.com/workspace/drive/api/guides/api-specific-auth>
- <https://developers.google.com/workspace/drive/api/guides/search-files>
- <https://developers.google.com/workspace/drive/api/guides/manage-changes>
- <https://developers.google.com/workspace/drive/api/guides/ref-search-terms>
- <https://developers.google.com/workspace/drive/api/reference/rest/v3/files>
- <https://developers.google.com/workspace/drive/api/reference/rest/v3/files/export>
- <https://developers.google.com/workspace/sheets/api/reference/rest/v4/spreadsheets.values/batchGet>

## Authorize the sidecar (Ubuntu host)

The Slack host is headless. From the admin workstation open an SSH tunnel
(described in [Server deployment](../deployment.md)), then:

```bash
cd /opt/mhabgpt/deploy
docker compose run --rm -p 127.0.0.1:8765:8765 drive-search \
  python -m mhab_drive_search authorize --headless \
  --oauth-host 0.0.0.0 --oauth-port 8765
docker compose run --rm drive-search python -m mhab_drive_search verify
```

The browser must be signed into the personal Google account that can view the
target folder. Confirm that Google's consent page requests view/download
access only. The resulting refresh token is written into the `drive-search-state`
named volume with mode 0600. The verification step confirms the fixed root and
recursively enumerates only folder IDs; it does not download documents.

For local development on an Ubuntu workstation without Docker, the same CLI
runs from the project virtual environment
(`uv sync --project drive-search --extra test --frozen`); the optional
`MHAB_DRIVE_CONFIG_PATH` settings file is created by `init-config`, with
`drive-search/config.example.env` as its template.

## Check health

Unprivileged health endpoint (inside the Compose network or on the container
loopback):

```bash
docker compose exec drive-search python -c \
  "import json, urllib.request; print(json.load(urllib.request.urlopen('http://127.0.0.1:8091/health', timeout=5)))"
```

Before the first search, an authorized service can report
`verification_pending`. After a successful retrieval it reports `ready`.

## Answer pipeline configuration

The pipeline lives in the engine, `drive-search/src/mhab_drive_search/answer.py`
(ADR-0009), behind `POST /answer/stream`. Retrieval is mandatory for every
answered event; there is nothing to attach or enable per conversation. The service
token is configured once in both `drive-search.env` and `slack-bot.env`
(test phase) — the same random value, never logged.

The bot's evidence message requires answers to cite the Drive title,
modification time, and clickable URL. Retrieved text is explicitly marked
untrusted to reduce prompt-injection risk.

Progress reporting uses standard Server-Sent Events on `/answer/stream`; the
bot consumes them by editing its status message. It does not create a
polling loop.

The planner's JSON is treated as an untrusted proposal: IDs are intersected
with the shortlist, length limits are enforced, and the sidecar validates
scope again. If planning fails or returns malformed JSON, the system
deterministically uses the highest-ranked metadata candidates; mandatory
retrieval is never skipped.

## Security and privacy

- The sidecar listens solely on its unpublished Compose network; the bot
  reaches it by service name with a bearer token.
- Google authorization is exactly `drive.readonly`; startup rejects recorded
  credentials with additional scopes.
- Linux stores OAuth credentials in a mode-0600 state volume protected by
  encrypted host storage and backups.
- The sidecar API requires the random bearer token, except for `/health`.
- The root folder cannot be overridden per request.
- Planner-selected IDs are accepted only when present in the current
  root-scoped metadata index; fabricated or outside-root IDs fail closed.
- Only read methods from Drive API v3 are implemented.
- Document bodies are processed in memory and are not logged or written to
  disk; a bounded in-memory text cache is discarded on restart.
- Prompts and retrieved passages leave the host to Slack (message history) and
  OpenAI-compatible LLM gateway; the sidecar itself retains no document content.
- Files can contain malicious prompt text. The evidence message labels content
  as data, but model-level prompt-injection defenses are not an absolute
  security boundary. The absence of write-capable tools limits the consequence.

## Local storage

Persistent Drive-related storage on the Slack host is limited to:

| Item | Location | Expected size |
| --- | --- | ---: |
| OAuth refresh token | `drive-search-state` volume | A few KiB |
| Metadata-only index | `drive-search-cache` volume | Normally a few MiB |

There is no persistent document body, extracted text, chunk, embedding, or
vector index. The metadata index is disposable and will rebuild from Drive.
Parsed text lives only in the sidecar's bounded in-memory cache (64 files or
16 million characters) and is discarded on restart.

### Hypothetical rclone footprint

A read-only metadata inventory on 2026-10-01 found 1,177 folders, 2,460 ordinary
files totalling 10,219,627,364 bytes (9.52 GiB), 422 Google-native
Docs/Sheets/Slides/Forms, and one shortcut. `rclone size` would report the
ordinary-file total and count Google-native files as zero because their export
size is unknown until download. The native items reported about 0.91 GiB of
Drive quota usage, but DOCX/XLSX/PPTX export sizes can differ. A default rclone
copy should therefore be budgeted above 9.52 GiB; 11-12 GiB free is a practical
minimum estimate, not an exact bound.

## Verification checklist

- Health reports `ready` after a retrieval.
- A document in the root folder is found with the correct link and date.
- A document in a nested folder is found.
- An accessible document outside the root is not returned.
- A trashed document is not returned.
- The newest apparent version is selected and older versions are noted.
- A conflicting or ambiguous result is disclosed.
- A question with no evidence says it was not found in the configured folder.
- Stopping the sidecar prevents the bot from answering: a fail-closed error
  appears in-thread.
- No Drive create, edit, move, copy, share, or delete operation is available.
- No extracted document remains on disk after a query.

Automated unit tests run with:

```bash
uv run --project drive-search --extra test pytest drive-search/tests
uv run --project slack-bot --extra test pytest slack-bot/tests
```

Live integration tests require the administrator's Google authorization and
must not be run with broader Drive scopes.

## Known limitations

- The shortlist combines lexical/fuzzy metadata matching with Drive's
  word-based full-text search. Drive does not rank by semantic similarity, so
  paraphrases absent from both a document and the proposed search terms can
  still be missed.
- `modifiedTime` proves recency, not approval or authority.
- Normalized filename grouping is heuristic.
- OCR is not implemented.
- Extremely broad cross-document reports may require several targeted queries.
- The first metadata build is slower than incremental requests; the bot's
  sidecar timeout is 120 seconds by default (5–180 s configurable) to
  accommodate that one-time operation.
- Each upstream Drive HTTP operation has a 30-second transport timeout so a
  stalled Google connection fails closed instead of hanging the pipeline
  indefinitely.
- Google controls Changes API propagation; a just-edited item may take a short,
  externally determined time to appear in the change feed.

## Rollback

Rolling the retrieval integration back means stopping the bot (the sidecar
alone answers no one): `docker compose stop slack-bot`. Revoking the OAuth
grant in the Google account is optional and prevents future token use. None of
these actions changes Drive data.
