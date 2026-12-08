"""Shared fakes: an in-memory sidecar (SSE contract) and a scripted LLM gateway."""

from __future__ import annotations

import json
from typing import Any

import httpx
import pytest


@pytest.fixture
def anyio_backend():
    return "asyncio"


class FakeSidecar:
    """Serves the sidecar's SSE endpoints inside httpx via a MockTransport."""

    def __init__(
        self,
        candidates: list[dict[str, Any]] | None = None,
        sources: list[dict[str, Any]] | None = None,
        *,
        fail_with: int | None = None,
        candidates_by_call: list[list[dict[str, Any]]] | None = None,
    ) -> None:
        self.candidates = candidates if candidates is not None else [_candidate("file-a")]
        self.sources = sources if sources is not None else [_source("file-a")]
        self.fail_with = fail_with
        # Optional per-call shortlists, used by the query-expansion test.
        self.candidates_by_call = candidates_by_call
        self.candidate_call = 0
        self.requests: list[tuple[str, dict]] = []
        self.progress_events = [
            {"phase": "candidate_search", "candidate_files": len(self.candidates)}
        ]

    def handler(self, request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        self.requests.append((request.url.path, body))
        if request.headers.get("Authorization") != "Bearer test-service-token":
            return httpx.Response(401, json={"detail": "invalid service token"})
        if self.fail_with is not None:
            return httpx.Response(self.fail_with, json={"detail": "sidecar unavailable"})
        if request.url.path == "/candidates/stream":
            candidates = self.candidates
            if self.candidates_by_call:
                index = min(self.candidate_call, len(self.candidates_by_call) - 1)
                candidates = self.candidates_by_call[index]
                self.candidate_call += 1
            payload = {
                "root_folder_id": "fixed-root",
                "refreshed_at": "2026-12-01T00:00:00Z",
                "indexed_files": 20,
                "indexed_folders": 4,
                "candidates": candidates,
            }
            return self._sse(payload)
        if request.url.path == "/retrieve/selected/stream":
            file_ids = body["file_ids"]
            sources = [
                source for source in self.sources if source["file_id"] in file_ids
            ]
            payload = {
                "query": body["query"],
                "searched_at": "2026-12-01T00:00:00Z",
                "root_folder_id": "fixed-root",
                "sources": sources,
                "estimated_evidence_tokens": 20 if sources else 0,
                "notices": [],
            }
            return self._sse(payload)
        return httpx.Response(404, json={"detail": "not found"})

    def _sse(self, result: dict[str, Any]) -> httpx.Response:
        lines = [f"data: {json.dumps({'type': 'progress', **event})}\n\n" for event in self.progress_events]
        lines.append(f"data: {json.dumps({'type': 'result', 'data': result})}\n\n")
        return httpx.Response(
            200,
            headers={"content-type": "text/event-stream"},
            content="".join(lines).encode(),
        )

    def transport(self) -> httpx.AsyncClient:
        return httpx.AsyncClient(transport=httpx.MockTransport(self.handler))


class FakeLLM:
    """Scripted chat_completion records every call."""

    def __init__(self, replies: list[str] | None = None, *, error: Exception | None = None) -> None:
        self.replies = list(replies or ['{"selected_file_ids":["file-a"],"search_queries":[]}'])
        self.error = error
        self.calls: list[dict[str, Any]] = []
        self.last = ""

    async def chat_completion(self, **kwargs: Any) -> str:
        self.calls.append(kwargs)
        if self.error is not None:
            raise self.error
        if self.replies:
            self.last = self.replies.pop(0)
        return self.last

    async def aclose(self) -> None:  # parity with LLMClient
        return None


def _candidate(file_id: str, score: float = 10.0) -> dict[str, Any]:
    return {
        "file_id": file_id,
        "title": f"Procedure {file_id}",
        "path": f"MHAB/Operations/Procedure {file_id}",
        "mime_type": "application/vnd.google-apps.document",
        "modified_time": "2026-11-30T00:00:00Z",
        "size": 100,
        "url": f"https://drive.google.com/file/d/{file_id}/view",
        "score": score,
    }


def _source(file_id: str) -> dict[str, Any]:
    return {
        "file_id": file_id,
        "title": f"Procedure {file_id}",
        "modified_time": "2026-11-30T00:00:00Z",
        "mime_type": "application/vnd.google-apps.document",
        "url": f"https://drive.google.com/file/d/{file_id}/view",
        "freshness_note": "",
        "passages": [{"text": "Current evidence", "score": 4.0, "estimated_tokens": 3}],
    }
