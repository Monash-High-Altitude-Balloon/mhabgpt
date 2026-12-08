"""Shared fake: an in-memory engine serving POST /answer/stream (ADR-0009).

Every request and event is validated against the engine's own contract in
``mhab_drive_search.schemas``, so a contract break fails these tests.
"""

from __future__ import annotations

import json
from typing import Any

import httpx
import pytest

from mhab_drive_search.schemas import AnswerRequest, AnswerResult, HealthResponse


@pytest.fixture
def anyio_backend():
    return "asyncio"


def answer_event(markdown: str = "Purge monthly ([Procedure](https://drive.example.test/a)).") -> dict[str, Any]:
    result = AnswerResult(
        markdown=markdown,
        searched_at="2026-12-01T00:00:00Z",
        sources=[{"title": "Procedure", "url": "https://drive.example.test/a", "modified_time": "2026-11-30T00:00:00Z"}],
        notices=[],
    )
    return {"type": "answer", **result.model_dump(mode="json")}


def progress_event(phase: str, elapsed: int = 0, **counts: Any) -> dict[str, Any]:
    return {"type": "progress", "phase": phase, "elapsed_seconds": elapsed, **counts}


class FakeEngine:
    """Scripted /answer/stream and /health over httpx.MockTransport."""

    def __init__(
        self,
        events: list[dict[str, Any]] | None = None,
        *,
        status_code: int = 200,
        health: dict[str, Any] | None = None,
        raise_error: Exception | None = None,
    ) -> None:
        self.events = events if events is not None else [
            progress_event("starting"),
            progress_event("candidate_search", 1, candidate_files=3),
            progress_event("llm_planning", 2, candidate_files=3),
            progress_event("answering", 5, sources=1),
            answer_event(),
        ]
        self.status_code = status_code
        self.health = health or {"status": "ready", "authorized": True, "root_verified": True, "answer_configured": True}
        self.raise_error = raise_error
        self.requests: list[dict[str, Any]] = []

    def handler(self, request: httpx.Request) -> httpx.Response:
        if self.raise_error is not None:
            raise self.raise_error
        if request.url.path == "/health":
            HealthResponse.model_validate(self.health)
            return httpx.Response(200, json=self.health)
        if request.headers.get("Authorization") != "Bearer test-service-token":
            return httpx.Response(401, json={"detail": "invalid service token"})
        assert request.url.path == "/answer/stream"
        body = json.loads(request.content)
        AnswerRequest.model_validate(body)  # the bot's payload honours the contract
        self.requests.append(body)
        if self.status_code != 200:
            return httpx.Response(self.status_code, json={"detail": "engine error"})
        lines = [f"data: {json.dumps(event)}\n\n" for event in self.events]
        return httpx.Response(200, headers={"content-type": "text/event-stream"}, content="".join(lines).encode())

    def client(self) -> httpx.AsyncClient:
        return httpx.AsyncClient(transport=httpx.MockTransport(self.handler))
