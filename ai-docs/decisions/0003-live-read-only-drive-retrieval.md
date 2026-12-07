# ADR-0003: Use live read-only Google Drive retrieval

## Status

Accepted and implemented.

## Context

The only relevant MHAB knowledge source is a Google Drive folder accessible to
a personal Google account. The account is not the folder owner. Answers must
prefer current information, show sources, and use little local storage. Every
MHAB-GPT question must pass through retrieval.

## Decision

Use a loopback-only sidecar authorized with exactly `drive.readonly`. Maintain a
metadata-only index for the fixed folder, refresh it with Drive Changes, use the
existing chat model to select from a bounded shortlist, extract a small number
of files in memory, and inject bounded passages through a mandatory Open WebUI
model filter.

Do not mirror document content, build a persistent vector database, rely on
optional model tool calling, or introduce a separate summarization model. The
small SQLite index may contain IDs, names, folder paths, types, timestamps, and
sizes only. Use the existing chat model for retrieval planning and evidence
synthesis.

## Consequences

- Results reflect accessible Drive state at query time and retain direct source
  links.
- Persistent local storage remains very small.
- Retrieval depends on Google availability, OAuth health, metadata matching,
  and the configured model's file-selection quality.
- The filter must fail closed to avoid silently ungrounded answers.
- Drive `modifiedTime` can select recency but cannot establish approval without
  an additional organisational status convention.
- LLM query expansion adds semantic normalization without storing embeddings or
  document content.
