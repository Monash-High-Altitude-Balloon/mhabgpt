# Repository implementation rules

## Standards first

- Prefer documented Slack and OpenAI-compatible (OpenCode Zen) features,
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
- Every request through the `MHAB-GPT` model must retrieve before generation;
  optional model tool calling is not sufficient.
- Prefer Google Drive API query semantics and standard information-retrieval
  techniques over document-specific rules or hard-coded answers.
- Never add write-capable Drive scopes or endpoints.
