# ADR-0004: Standards-first integration with minimal custom glue

## Status

Accepted.

## Context

MHAB-GPT must search one actively maintained Google Drive folder before every
answer, use only read permission, expose current sources, and avoid a large
local document/index copy. The implementation should use solved, supported
integration patterns rather than bespoke infrastructure.

## Decision

Use documented platform and provider interfaces first. Custom code is allowed
only for a requirement that the supported alternatives do not meet, and must
remain a narrow adapter with a documented removal path.

For the current Drive integration:

- Use Google's official Drive API and OAuth libraries with the single
  `drive.readonly` scope.
- Use Open WebUI's supported model-filter extension point to guarantee that
  retrieval runs before every `MHAB-GPT` request.
- Keep the loopback retrieval process a small authenticated FastAPI/OpenAPI
  adapter. It owns no Drive writes and no persistent document-content index.
- Use the standard hierarchical-retrieval pattern: metadata-only SQLite/FTS5,
  Drive Changes for incremental freshness, lexical/fuzzy shortlisting, bounded
  LLM planning with structured JSON, server-side ID validation, then targeted
  in-memory extraction. Do not add rules for particular people, documents, or
  answers.

## Standard alternatives assessed

| Option | Why it is not the current fit |
| --- | --- |
| Open WebUI Google Drive picker | Imports user-selected files into chat; it is not automatic live search of an entire folder. |
| Open WebUI `oikb` Google Drive sync | Standard incremental sync, but it copies Drive files into an Open WebUI knowledge base and maintains a local retrieval index. |
| Open WebUI external knowledge source | Standard live RAG, but requires a separately maintained Qdrant, Milvus, or pgvector vector database and matching embeddings. |
| Native MCP/OpenAPI model tool | Standard tool integration, but tool selection is model-controlled and can be skipped; it cannot enforce retrieval on every question. |

Official references:

- <https://docs.openwebui.com/features/chat-conversations/rag/>
- <https://docs.openwebui.com/features/extensibility/mcp/>
- <https://github.com/open-webui/oikb>
- <https://developers.google.com/workspace/drive/api/guides/search-files>

## Consequences

- The custom surface stays limited to retrieval adaptation and mandatory
  routing; OAuth, Drive access, HTTP schemas, and Open WebUI extension behavior
  use maintained libraries and interfaces.
- The first stage remains lexical/fuzzy because Drive API does not expose
  semantic whole-Drive search. The existing configured LLM provides a bounded
  query-normalization and file-selection stage; validation remains deterministic
  and is covered by tests.
- If Open WebUI later supports mandatory, live, folder-scoped Drive retrieval
  without local indexing, replace the adapter rather than extending it.

## Amendment (2026-12-07): Slack bot replaces the Open WebUI filter

Open WebUI was retired (ADR-0006). The mandatory-retrieval extension point is
now the Slack bot itself, which is still minimal standards-first glue:

- Slack Socket Mode is Slack's documented outbound transport, chosen because
  the DMZ forbids inbound URLs (this replaced the assessed Events-API
  alternative, which needs a public HTTPS endpoint).
- Model calls use the documented OpenAI-compatible
  `/chat/completions` endpoint of a model gateway (`LLM_BASE_URL`); no proxy
  or custom protocol sits between bot and model.
- The bot reuses the sidecar's documented SSE/JSON contract unchanged.
- The poll-merge deployer (systemd timer + one script +
  `:main-<shortsha>` tags) is the smallest outbound-only replacement for a
  webhook-driven deploy; it is a candidate for replacement if GitHub
  introduces a runner model that can dial out from a DMZ without an inbound
  hole.

The rules are unchanged: custom code stays a narrow adapter with a documented
removal path, and retrieval remains mandatory and fail-closed.
