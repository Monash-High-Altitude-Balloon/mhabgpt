from __future__ import annotations

import json
from typing import Any

import httpx
import pytest
from conftest import FakeSidecar, FakeLLM, _candidate, _source

from mhab_slack_bot.pipeline import (
    MARKER,
    RetrievalPipeline,
    RetrievalUnavailableError,
)
from mhab_slack_bot.settings import Settings
from mhab_slack_bot.llm import ModelError


def _settings(**overrides: Any) -> Settings:
    values: dict[str, Any] = {
        "SLACK_BOT_TOKEN": "xoxb-test",
        "SLACK_APP_TOKEN": "xapp-test",
        "LLM_BASE_URL": "https://gateway.example.test/v1",
        "LLM_API_KEY": "test-key",
        "MHAB_DRIVE_SERVICE_TOKEN": "test-service-token",
    }
    values.update(overrides)
    return Settings(**values)


def _pipeline(
    sidecar: FakeSidecar,
    llm: FakeLLM,
    **overrides: Any,
) -> RetrievalPipeline:
    return RetrievalPipeline(_settings(**overrides), llm, client=sidecar.transport())


def test_contract_pinned_by_the_sidecar_schemas():
    """The fake payloads above must satisfy the sidecar's response models."""
    from mhab_drive_search.schemas import CandidateResponse, RetrieveResponse

    CandidateResponse.model_validate(
        {
            "root_folder_id": "fixed-root",
            "refreshed_at": "2026-12-01T00:00:00Z",
            "indexed_files": 20,
            "indexed_folders": 4,
            "candidates": [_candidate("file-a")],
        }
    )
    from conftest import _source

    RetrieveResponse.model_validate(
        {
            "query": "q",
            "searched_at": "2026-12-01T00:00:00Z",
            "root_folder_id": "fixed-root",
            "sources": [_source("file-a")],
            "estimated_evidence_tokens": 20,
            "notices": [],
        }
    )


@pytest.mark.anyio
async def test_happy_path_retrieves_then_answers_with_cited_evidence():
    sidecar = FakeSidecar()
    llm = FakeLLM(
        replies=[
            '{"selected_file_ids":["file-a"],"search_queries":[]}',
            "Per Procedure file-a (2026-11-30), purge monthly — see the URL.",
        ]
    )
    statuses: list[str] = []

    async def status(description: str) -> None:
        statuses.append(description)

    pipeline = _pipeline(sidecar, llm)
    answer = await pipeline.answer(
        [{"role": "user", "content": "what is the purge procedure?"}], status=status
    )
    assert "Procedure file-a" in answer

    paths = [path for path, _ in sidecar.requests]
    assert paths == ["/candidates/stream", "/retrieve/selected/stream"]
    assert sidecar.requests[0][1] == {"queries": ["what is the purge procedure?"], "limit": 50}
    assert sidecar.requests[1][1] == {
        "query": "what is the purge procedure?",
        "file_ids": ["file-a"],
    }

    # Planner ran with no reasoning; the answer inherited its evidence message.
    planner_call, answer_call = llm.calls
    assert planner_call["reasoning_effort"] == "none"
    assert planner_call["max_tokens"] == 500
    assert answer_call["reasoning_effort"] == "low"
    grounding = answer_call["messages"][1]["content"]
    assert grounding.startswith(MARKER)
    assert "https://drive.google.com/file/d/file-a/view" in grounding
    assert statuses and statuses[0] == "Searching the MHAB Drive…"
    assert statuses[-1] == "Drafting the answer…"


@pytest.mark.anyio
async def test_planner_expanded_queries_trigger_one_replanning_round():
    sidecar = FakeSidecar(
        candidates_by_call=[
            [_candidate("file-a")],
            [_candidate("file-a"), _candidate("file-b", 9.0)],
        ],
        sources=[_source("file-a"), _source("file-b")],
    )
    llm = FakeLLM(
        replies=[
            # First plan asks for an expansion query...
            '{"selected_file_ids":["file-a"],"search_queries":["payload"]}',
            # ...which returns a new candidate the second plan selects.
            '{"selected_file_ids":["file-b"],"search_queries":[]}',
            "answer",
        ]
    )
    pipeline = _pipeline(sidecar, llm)
    await pipeline.answer([{"role": "user", "content": "payload mass?"}])

    assert sidecar.requests[1][1]["queries"] == ["payload mass?", "payload"]
    assert sidecar.requests[2][1]["file_ids"] == ["file-b"]
    assert [path for path, _ in sidecar.requests] == [
        "/candidates/stream",
        "/candidates/stream",
        "/retrieve/selected/stream",
    ]


@pytest.mark.anyio
async def test_planner_json_repair_accepts_fenced_and_wrapped_output():
    assert RetrievalPipeline.json_object('```json\n{"selected_file_ids":["one"]}\n```') == {
        "selected_file_ids": ["one"]
    }
    assert RetrievalPipeline.json_object('prose {"selected_file_ids":["two"]} prose') == {
        "selected_file_ids": ["two"]
    }
    with pytest.raises(ValueError, match="did not return JSON"):
        RetrievalPipeline.json_object("no json at all")


@pytest.mark.anyio
async def test_broken_planner_falls_back_to_shortlist_order():
    sidecar = FakeSidecar(candidates=[_candidate("file-a"), _candidate("file-b", 9.0)])
    llm = FakeLLM(replies=["the planner said no", "answer"])
    pipeline = _pipeline(sidecar, llm)
    await pipeline.answer([{"role": "user", "content": "anything?"}])
    assert sidecar.requests[-1][1]["file_ids"] == ["file-a", "file-b"]


@pytest.mark.anyio
async def test_planner_never_selects_invented_ids():
    sidecar = FakeSidecar(candidates=[_candidate("file-a")])
    llm = FakeLLM(
        replies=[
            '{"selected_file_ids":["invented"],"search_queries":[]}',
            "answer",
        ]
    )
    pipeline = _pipeline(sidecar, llm)
    await pipeline.answer([{"role": "user", "content": "anything?"}])
    assert sidecar.requests[-1][1]["file_ids"] == ["file-a"]  # fallback order


@pytest.mark.anyio
async def test_fail_closed_when_the_sidecar_returns_5xx():
    sidecar = FakeSidecar(fail_with=503)
    llm = FakeLLM(replies=[])
    pipeline = _pipeline(sidecar, llm)
    with pytest.raises(RetrievalUnavailableError):
        await pipeline.answer([{"role": "user", "content": "anything?"}])
    assert llm.calls == []  # never generated an answer without evidence


@pytest.mark.anyio
async def test_fail_closed_when_the_sidecar_refuses_connection():
    class DeadTransport(httpx.AsyncClient):
        def __init__(self) -> None:
            super().__init__(transport=httpx.MockTransport(self._fail))

        @staticmethod
        def _fail(request: httpx.Request) -> httpx.Response:
            raise httpx.ConnectError("sidecar unavailable", request=request)

    llm = FakeLLM(replies=[])
    pipeline = RetrievalPipeline(_settings(), llm, client=DeadTransport())
    with pytest.raises(RetrievalUnavailableError):
        await pipeline.answer([{"role": "user", "content": "anything?"}])


@pytest.mark.anyio
async def test_empty_shortlist_produces_not_found_evidence_without_selection():
    sidecar = FakeSidecar(candidates=[])
    sidecar.progress_events = []
    llm = FakeLLM(replies=["answer"])
    pipeline = _pipeline(sidecar, llm)
    await pipeline.answer([{"role": "user", "content": "anything?"}])
    assert [path for path, _ in sidecar.requests] == ["/candidates/stream"]
    grounding = llm.calls[0]["messages"][1]["content"]
    assert "No metadata candidates matched the question." in grounding


@pytest.mark.anyio
async def test_one_followup_round_when_the_first_selection_has_no_evidence():
    sidecar = FakeSidecar(
        candidates=[_candidate("primary"), _candidate("secondary", 9.0)],
        sources=[],
    )
    llm = FakeLLM(
        replies=[
            '{"selected_file_ids":["primary"],"search_queries":[]}',
            "answer",
        ]
    )

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        if request.url.path == "/candidates/stream":
            return original_handler(request)
        sidecar.requests.append((request.url.path, body))
        selected = body.get("file_ids", [])
        sources = [] if selected == ["primary"] else [_source("secondary")]
        payload = {
            "query": body.get("query", "q"),
            "searched_at": "2026-12-01T00:00:00Z",
            "root_folder_id": "fixed-root",
            "sources": sources,
            "estimated_evidence_tokens": 5 if sources else 0,
            "notices": [],
        }
        return httpx.Response(
            200,
            headers={"content-type": "text/event-stream"},
            content=f"data: {json.dumps({'type': 'result', 'data': payload})}\n\n".encode(),
        )

    original_handler = sidecar.handler
    sidecar.handler = handler  # type: ignore[method-assign]
    pipeline = _pipeline(sidecar, llm, MAX_SELECTED_FILES=1)
    await pipeline.answer([{"role": "user", "content": "anything?"}])

    selected_calls = [call for call in sidecar.requests if call[0] == "/retrieve/selected/stream"]
    assert [call[1]["file_ids"] for call in selected_calls] == [["primary"], ["secondary"]]


@pytest.mark.anyio
async def test_llm_failure_propagates_as_model_error_not_silence():
    sidecar = FakeSidecar()
    llm = FakeLLM(error=ModelError("LLM call failed after 5 retries: HTTP 429", attempts=6, retries=5))
    pipeline = _pipeline(sidecar, llm)
    with pytest.raises(ModelError):
        await pipeline.answer([{"role": "user", "content": "anything?"}])


@pytest.mark.anyio
async def test_health_probe_reports_sidecar_state():
    healthy = FakeSidecar()

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/health":
            return httpx.Response(200, json={"status": "ready"})
        return FakeSidecar.handler(healthy, request)

    healthy.handler = handler  # type: ignore[method-assign]
    pipeline = _pipeline(healthy, FakeLLM())
    assert await pipeline.health_ok() is True

    class DeadTransport(httpx.AsyncClient):
        def __init__(self) -> None:
            super().__init__(
                transport=httpx.MockTransport(
                    lambda request: (_ for _ in ()).throw(httpx.ConnectError("down"))
                )
            )

    pipeline = RetrievalPipeline(_settings(), FakeLLM(), client=DeadTransport())
    assert await pipeline.health_ok() is False
