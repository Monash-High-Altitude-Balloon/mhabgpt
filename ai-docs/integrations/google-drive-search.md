# Google Drive search integration

## Purpose and status

This integration makes the specified MHAB Google Drive folder the live source
for MHAB-GPT answers. Every request to the MHAB-GPT model is searched against
Drive before it reaches the language model. Results include the source title,
Drive modification time, and a direct Drive link.

The integration is active. It uses the authorized personal Google account with
exactly `drive.readonly`, and the visible Open WebUI launcher automatically
starts the sidecar and enforces the filter on the `MHAB-GPT` model preset.

## Implementation plan and status

| Phase | Deliverable | Status |
| --- | --- | --- |
| 1 | Architecture, security boundary, freshness policy, and context budget | Complete |
| 2 | Read-only sidecar, DPAPI token storage, fixed-folder scoping, extraction, ranking, and API authentication | Complete |
| 3 | Open WebUI mandatory filter source, launchers, documentation, and unit tests | Complete |
| 4 | Google Cloud OAuth client and personal-account authorization | Complete |
| 5 | Live authenticated retrieval, source metadata, and scope verification | Complete |
| 6 | Import filter and attach it only to the MHAB-GPT model preset | Complete |
| 7 | User acceptance using representative MHAB questions and source checks | Pending representative questions |
| 8 | Combine the services under the visible foreground launcher | Complete |
| 9 | Metadata index, Drive Changes refresh, LLM planning, ID validation, and bounded second round | Complete |

The model preset is public-readable to local Open WebUI users. The Drive filter
is active but non-global, so other model entries are not silently grounded in
Drive.

| Setting | Required value |
| --- | --- |
| Root folder | `MHAB_DRIVE_ROOT_FOLDER_ID` in the private configuration (never committed) |
| Authorization | Personal Google account that can view the folder |
| OAuth scope | `https://www.googleapis.com/auth/drive.readonly` only |
| Sidecar address | Windows: `http://127.0.0.1:8091`; Compose: `http://drive-search:8091` |
| Model backend | The configured LiteLLM connection (`MHAB_BASE_MODEL_ID`) |
| Persistent content index | None; metadata-only SQLite/FTS5 index |
| Separate summarization model | Not required |

## Design

```text
Browser -> Open WebUI :8080 -> mandatory Drive filter
                                  |
                                  v
                  sidecar metadata index + Drive Changes
                                  |
                       lexical/fuzzy top 50
                                  |
                                  v
              configured LLM selects IDs + search terms
                                  |
                    server validates fixed-root IDs
                                  |
                    parse at most 5 files in memory
                                  |
                                  v
               bounded passages + current source metadata
                                  |
                                  v
                  litellm.example.org answer generation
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

1. The Open WebUI inlet filter removes evidence injected during earlier turns.
2. It trims old conversation messages to its configured history budget.
3. It emits Open WebUI-native `status` events and calls streaming sidecar
   endpoints. Standard Server-Sent Events report metadata indexing/changes,
   shortlist counts, LLM planning, and `parsed/total` files with the current
   filename every 10 seconds.
4. On first use, the sidecar recursively enumerates the fixed root into a local
   metadata index containing only file ID, title, folder path, MIME type,
   modification time, size, parent ID, and link. No description or body text is
   stored.
5. Before each shortlist and selected retrieval, the sidecar applies the Google
   Drive Changes feed. File edits, additions, moves, and deletions are reflected
   incrementally. A folder topology change triggers a safe scoped rebuild.
6. SQLite FTS5, token overlap, fuzzy name/path matching, and recency rank the
   metadata. In parallel, Google Drive's own full-text index is queried with
   `fullText contains` (one all-terms and one any-term search per query,
   account-wide, retried on transient errors). Content hits are kept only if
   the file is a supported item in the metadata index beneath the fixed root,
   and are merged into the shortlist with a rank-decayed boost. This finds
   names, part numbers and other text inside documents whose titles do not
   match, without storing any content locally. At most 50 candidate files
   result; unsupported, trashed and `~$` lock files are excluded.
7. The existing configured chat model receives only the question and candidate
   metadata. It returns structured JSON containing normalized search queries
   and at most five file IDs. It does not receive OAuth credentials or direct
   Drive access. The planning call uses `reasoning_effort: none` (valve
   `planner_reasoning_effort`); with reasoning enabled the 500-token output
   budget was consumed before the JSON, silently forcing the fallback order.
8. Expanded terms are used for one new metadata shortlist. If that adds files,
   the LLM selects again from the improved shortlist.
9. The sidecar rejects every selected ID that is not a supported file in the
   metadata index beneath the fixed root. The LLM cannot widen access scope.
10. At most five validated files are downloaded to memory and parsed,
    concurrently (four workers, each with its own Drive client because httplib2
    is not thread-safe). Parsed text is kept in a bounded in-memory cache keyed
    by file ID and `modifiedTime`, so an edited file is always fetched again and
    nothing is written to disk. Apparent versions in the same folder are grouped
    by normalized name and the greatest Drive `modifiedTime` is selected even if
    the planner chose an older ID.
11. Text is temporarily chunked and ranked. At most eight passages within an
    8,000-token evidence budget are returned with source metadata.
12. If the first selected set yields no extractable evidence, the filter may
    perform exactly one additional bounded retrieval round using unselected
    shortlist candidates. There is no unbounded agent loop.
13. The filter injects the evidence as untrusted reference data. The existing
    chat model synthesizes the answer and citations, at `reasoning_effort: low`
    unless the client sets its own (valve `answer_reasoning_effort`).

Retrieval is fail-closed by default. If authorization, Drive, or the sidecar is
unavailable, the filter raises an error instead of allowing an apparently
grounded but unsearched answer.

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
| Retained conversation history | 6,000 estimated tokens |
| Fresh Drive evidence | 8,000 estimated tokens |
| Retrieved documents | 5 |
| Retrieved passages | 8 |
| Typical passage | 700 estimated tokens |

Token estimates conservatively use approximately four characters per token.
The model also needs room for its system prompt and response, so a model context
window of at least 32,000 tokens is recommended. Old injected evidence is
always removed and retrieved again; stale Drive text is not accumulated through
the conversation.

A separate summarization model is intentionally absent. The configured chat
model performs the small metadata-planning call and later synthesizes the
bounded evidence. Staged summarization is only warranted if measured answer
quality or unusually broad reports require it.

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
3. Configure the OAuth consent screen. Use **Internal** only when the account is
   in the same managed Google Workspace organisation; otherwise use
   **External** and add the personal account as a test user while configuring.
4. Create an OAuth client with application type **Desktop app**.
5. Download its JSON file to a private location outside this repository.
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

## Install and configure

The following procedure is for the Windows prototype. For a headless Ubuntu
server, use the SSH-tunnel OAuth procedure in
[Server deployment](../deployment.md); do not copy the Windows DPAPI token.

Run from the repository root:

```powershell
.\setup-drive-search.bat
.\drive-search\.venv\Scripts\python.exe -m mhab_drive_search init-config
```

The second command creates:

```text
backend/shared/secrets/drive-search/config.env
```

It includes the fixed folder ID and a randomly generated sidecar bearer token.
Edit only `MHAB_DRIVE_CLIENT_SECRETS_PATH` to contain the full path of the
downloaded Google OAuth client JSON. Keep the file private; `backend/` is
excluded from version control.

Authorize and verify:

```powershell
.\authorize-drive-search.bat
```

The browser must be signed into the personal Google account that can view the
target folder. Confirm that Google's consent page requests view/download access
only. The resulting refresh token is encrypted with Windows DPAPI for the
current Windows account and saved beneath `backend/shared/secrets/drive-search/`.

The verification step confirms the fixed root and recursively enumerates only
folder IDs. It does not download documents.

## Run and check

Normal operation uses the main visible launcher:

```powershell
.\start-open-webui.bat
```

It configures the filter and preset, starts the Drive sidecar in the same
console, waits for its health endpoint, and then runs Open WebUI in the
foreground. Closing that window stops both. `start-drive-search.bat` is retained
for isolated sidecar diagnostics only.

Check its unprivileged health endpoint:

```powershell
Invoke-RestMethod http://127.0.0.1:8091/health
```

Before the first search, an authorized service can report
`verification_pending`. After a successful retrieval it reports `ready`.

To run an authenticated terminal test without putting the token in shell
history, read the private configuration into a temporary process variable and
remove it afterward. Alternatively, complete the Open WebUI setup below and
test through the UI.

## Open WebUI configuration

The filter source is:

```text
customizations/drive_grounding_filter.py
```

`customizations/configure_drive_grounding.py` performs the configuration
idempotently at every startup. It creates or updates:

- active, non-global filter `mhab_google_drive_grounding`;
- encrypted valves pointing to the loopback sidecar with `fail_closed=true`;
- model preset `mhab-gpt`, displayed as **MHAB-GPT**;
- base model from `MHAB_BASE_MODEL_ID` (an existing preset keeps its base when unset); and
- the preset's mandatory `filterIds` attachment and public-read grant.

It also makes `mhab-gpt` the default and pinned model for new chats. The filter
still remains non-global: deliberately selecting a different raw model bypasses
Drive rather than misrepresenting that model as MHAB-GPT.

Do not manually copy the service token into the UI. The configurator reads it
from the private file and Open WebUI encrypts it in its database.

Attaching the filter to the model preset makes retrieval deterministic for
every MHAB-GPT question. Registering only an optional model tool would not meet
this requirement because the language model could choose not to call it.

The filter's instructions require answers to cite the Drive title, modification
time, and clickable URL. Retrieved text is explicitly marked untrusted to
reduce prompt-injection risk.

Progress reporting uses standard Server-Sent Events and Open WebUI's supported
filter event emitter. It does not create a polling loop or proprietary UI
component.

The LLM planner uses Open WebUI's own configured base-model dispatch. Its JSON
is treated as an untrusted proposal: IDs are intersected with the shortlist,
length limits are enforced, and the sidecar validates scope again. If planning
fails or returns malformed JSON, the system deterministically uses the highest
ranked metadata candidates; mandatory retrieval is never skipped.

## Security and privacy

- Windows binds both services to loopback. Compose publishes only Open WebUI;
  the sidecar listens solely on its unpublished service network.
- Google authorization is exactly `drive.readonly`; startup rejects recorded
  credentials with additional scopes.
- OAuth credentials are DPAPI-encrypted on Windows. Linux stores them in a
  mode-0600 state volume protected by encrypted VM storage and backups.
- The sidecar API requires a random bearer token, except for `/health`.
- The root folder cannot be overridden per request.
- LLM-selected IDs are accepted only when present in the current root-scoped
  metadata index; fabricated or outside-root IDs fail closed.
- Only read methods from Drive API v3 are implemented.
- Document bodies are processed in memory and are not logged or written to
  disk; a bounded in-memory text cache is discarded on restart.
- Source snippets enter Open WebUI chat context and are transmitted to the
  configured `litellm.example.org` model backend. They may remain in Open WebUI's
  saved chat history even though the sidecar itself does not retain them.
- Files can contain malicious prompt text. The filter labels content as data,
  but model-level prompt-injection defenses are not an absolute security
  boundary. The absence of write-capable tools limits the consequence.

## Local storage

Persistent Drive-related storage is limited to:

| Item | Location | Expected size |
| --- | --- | ---: |
| Sidecar Python environment | `drive-search/.venv/` | Dependency files only |
| Runtime configuration | `backend/shared/secrets/drive-search/config.env` | A few KiB |
| DPAPI OAuth token | `backend/shared/secrets/drive-search/google-token.dpapi` | A few KiB |
| Metadata-only index | `backend/shared/cache/drive-search/metadata.sqlite3` | Normally a few MiB |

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
- Stopping the sidecar prevents MHAB-GPT from answering because the filter is
  fail-closed.
- No Drive create, edit, move, copy, share, or delete operation is available.
- No extracted document remains on disk after a query.

Automated unit tests run with:

```powershell
.\drive-search\.venv\Scripts\python.exe -m pytest drive-search\tests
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
- The first metadata build is slower than incremental requests. The filter
  timeout is 180 seconds to accommodate that one-time operation.
- Each upstream Drive HTTP operation has a 30-second transport timeout so a
  stalled Google connection fails closed instead of hanging the UI indefinitely.
- Google controls Changes API propagation; a just-edited item may take a short,
  externally determined time to appear in the change feed.

## Rollback

Because the launcher reapplies the mandatory configuration, rollback requires
removing the configurator and sidecar startup block from
`start-open-webui.bat`, then disabling or detaching **MHAB Google Drive
Grounding**. Revoking the OAuth grant in the Google account is optional and
prevents future token use. None of these actions changes Drive data.
