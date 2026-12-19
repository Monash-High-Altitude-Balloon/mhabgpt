"""Engine answer pipeline and the /answer/stream contract (ADR-0009)."""

from __future__ import annotations

from datetime import datetime, timezone
import json
from pathlib import Path
from typing import Any

import httpx
import pytest

import mhab_drive_search.app as app_module
from mhab_drive_search.answer import (
    CONTEXT_MARKER,
    MARKER,
    SEARCH_MARKER,
    AnswerSettings,
    ChatMessage,
    json_object,
    render_context,
    render_search,
    trim_history,
)
from mhab_drive_search.schemas import (
    AnswerRequest,
    Candidate,
    CandidateResponse,
    Passage,
    RetrieveResponse,
    SlackContextMessage,
    SlackSearchMessage,
    Source,
)
from mhab_drive_search.settings import Settings

TOKEN = "t" * 48
NOW = datetime(2026, 12, 1, tzinfo=timezone.utc)


@pytest.fixture
def anyio_backend():
    return "asyncio"


def _candidate(file_id: str) -> Candidate:
    return Candidate(
        file_id=file_id,
        title=f"{file_id} handbook",
        path=f"Team/{file_id}",
        mime_type="application/pdf",
        modified_time=NOW,
        size=100,
        url=f"https://drive.example.test/{file_id}",
        score=1.0,
    )


def _source(file_id: str) -> Source:
    return Source(
        file_id=file_id,
        title=f"{file_id} handbook",
        modified_time=NOW,
        mime_type="application/pdf",
        url=f"https://drive.example.test/{file_id}",
        freshness_note="current",
        passages=[Passage(text="The balloon fill is 3 kg.", score=1.0, estimated_tokens=8)],
    )


class FakeService:
    root_verified = True

    def __init__(self, *, candidates=None, sources=None, fail: bool = False) -> None:
        self.candidates = candidates if candidates is not None else [_candidate("file-a")]
        self.sources = sources if sources is not None else [_source("file-a")]
        self.fail = fail
        self.calls: list[tuple[str, Any]] = []

    def get_candidates(self, queries, limit, exclude_file_ids, progress=None):
        self.calls.append(("candidates", list(queries)))
        if self.fail:
            raise RuntimeError("Drive is down")
        if progress:
            progress({"phase": "candidate_search", "candidate_files": len(self.candidates)})
        return CandidateResponse(
            root_folder_id="fixed-root",
            refreshed_at=NOW,
            indexed_files=20,
            indexed_folders=4,
            candidates=self.candidates,
        )

    def retrieve_selected(self, query, file_ids, progress=None):
        self.calls.append(("selected", list(file_ids)))
        if progress:
            progress({"phase": "parsing", "parsed_files": 1, "total_files": len(file_ids)})
        return RetrieveResponse(
            query=query,
            searched_at=NOW,
            root_folder_id="fixed-root",
            sources=[s for s in self.sources if s.file_id in file_ids],
            estimated_evidence_tokens=8,
            notices=[],
        )


class FakeGateway:
    """Scripted OpenAI-compatible gateway: planner and answer replies."""

    def __init__(self, *, planner: str | None = None, answer_status: int = 200) -> None:
        self.planner = planner or json.dumps(
            {"selected_file_ids": ["file-a"], "search_queries": []}
        )
        self.answer_status = answer_status
        self.requests: list[dict[str, Any]] = []

    def handler(self, request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        self.requests.append(body)
        assert request.headers["Authorization"] == "Bearer test-key"
        assert request.url.path == "/v1/chat/completions"
        is_planner = "retrieval planner" in body["messages"][0]["content"]
        if is_planner:
            return _completion(self.planner)
        if self.answer_status != 200:
            return httpx.Response(self.answer_status, json={"error": {"type": "rate_limit"}})
        return _completion("The fill is 3 kg ([file-a handbook](https://drive.example.test/file-a)).")


def _completion(content: str) -> httpx.Response:
    return httpx.Response(200, json={"choices": [{"message": {"content": content}}]})


def _answer_settings(**overrides: Any) -> AnswerSettings:
    values: dict[str, Any] = {
        "base_url": "https://gateway.example.test/v1",
        "api_key": "test-key",
        "max_retries": 0,
        "retry_base_seconds": 0.1,
        "retry_max_seconds": 1,
    }
    values.update(overrides)
    return AnswerSettings(**values)


async def _stream(
    monkeypatch,
    service: FakeService,
    gateway: FakeGateway,
    *,
    messages: list[dict[str, str]] | None = None,
    context: list[dict[str, str]] | None = None,
    search: list[dict[str, str]] | None = None,
    answer_settings: AnswerSettings | None = None,
    token: str = TOKEN,
) -> tuple[int, list[dict[str, Any]]]:
    settings = Settings(
        root_folder_id="fixed-root",
        client_secrets_path=Path("unused.json"),
        service_token=TOKEN,
    )
    monkeypatch.setattr(app_module, "get_settings", lambda: settings)
    monkeypatch.setattr(
        app_module, "get_answer_settings", lambda: answer_settings or _answer_settings()
    )
    monkeypatch.setattr(
        app_module,
        "_llm_http_client",
        lambda s: httpx.AsyncClient(transport=httpx.MockTransport(gateway.handler)),
    )
    app_module.app.state.retrieval_service = service
    payload: dict[str, Any] = {
        "messages": messages or [{"role": "user", "content": "How heavy is the fill?"}]
    }
    if context is not None:
        payload["context"] = context
    if search is not None:
        payload["search"] = search
    transport = httpx.ASGITransport(app=app_module.app)
    async with httpx.AsyncClient(transport=transport, base_url="http://engine") as client:
        response = await client.post(
            "/answer/stream",
            headers={"Authorization": f"Bearer {token}"},
            json=payload,
        )
    events = [
        json.loads(line[5:].strip())
        for line in response.text.splitlines()
        if line.startswith("data:")
    ]
    return response.status_code, events


@pytest.mark.anyio
async def test_answer_stream_retrieves_then_answers_with_sources(monkeypatch):
    service = FakeService()
    gateway = FakeGateway()
    status, events = await _stream(monkeypatch, service, gateway)

    assert status == 200
    assert events[0]["type"] == "progress" and events[0]["phase"] == "starting"
    phases = [e["phase"] for e in events if e["type"] == "progress"]
    assert {"candidate_search", "llm_planning", "parsing", "answering"} <= set(phases)
    assert all("elapsed_seconds" in e for e in events if e["type"] == "progress")
    final = events[-1]
    assert final["type"] == "answer"
    assert "3 kg" in final["markdown"]
    assert final["sources"][0]["url"] == "https://drive.example.test/file-a"
    assert ("selected", ["file-a"]) in service.calls
    # The answer call carries the grounding evidence before the conversation.
    answer_request = gateway.requests[-1]
    assert answer_request["messages"][1]["content"].startswith(MARKER)
    assert answer_request["messages"][-1] == {"role": "user", "content": "How heavy is the fill?"}
    assert answer_request["reasoning_effort"] == "low"
    assert gateway.requests[0]["reasoning_effort"] == "none"


@pytest.mark.anyio
async def test_retrieval_failure_fails_closed_without_an_answer_call(monkeypatch):
    gateway = FakeGateway()
    status, events = await _stream(monkeypatch, FakeService(fail=True), gateway)

    assert status == 200
    assert events[-1]["type"] == "error"
    assert events[-1]["code"] == "retrieval_unavailable"
    assert not any(e["type"] == "answer" for e in events)
    assert gateway.requests == []


@pytest.mark.anyio
async def test_unconfigured_gateway_reports_not_configured_before_retrieval(monkeypatch):
    service = FakeService()
    status, events = await _stream(
        monkeypatch,
        service,
        FakeGateway(),
        answer_settings=AnswerSettings(base_url="", api_key=""),
    )
    assert events[-1] == {
        "type": "error",
        "code": "not_configured",
        "detail": "the model gateway is not configured on the engine",
    }
    assert service.calls == []


@pytest.mark.anyio
async def test_invalid_planner_json_falls_back_to_shortlist_order(monkeypatch):
    service = FakeService(
        candidates=[_candidate("file-a"), _candidate("file-b")],
        sources=[_source("file-a"), _source("file-b")],
    )
    status, events = await _stream(monkeypatch, service, FakeGateway(planner="not json"))
    assert events[-1]["type"] == "answer"
    assert ("selected", ["file-a", "file-b"]) in service.calls


@pytest.mark.anyio
async def test_exhausted_gateway_retries_report_model_busy(monkeypatch):
    status, events = await _stream(monkeypatch, FakeService(), FakeGateway(answer_status=429))
    assert events[-1]["type"] == "error"
    assert events[-1]["code"] == "model_busy"
    assert events[-1]["retries"] == 0


@pytest.mark.anyio
async def test_rejected_gateway_request_reports_model_error(monkeypatch):
    status, events = await _stream(monkeypatch, FakeService(), FakeGateway(answer_status=401))
    assert events[-1]["code"] == "model_error"


@pytest.mark.anyio
async def test_conversation_without_a_user_question_is_a_bad_request(monkeypatch):
    status, events = await _stream(
        monkeypatch,
        FakeService(),
        FakeGateway(),
        messages=[{"role": "assistant", "content": "Hello"}],
    )
    assert events[-1]["code"] == "bad_request"


@pytest.mark.anyio
async def test_answer_stream_requires_the_service_token(monkeypatch):
    status, events = await _stream(monkeypatch, FakeService(), FakeGateway(), token="x" * 48)
    assert status == 401
    assert events == []


@pytest.mark.anyio
async def test_health_reports_version_and_answer_configuration(monkeypatch):
    await _stream(monkeypatch, FakeService(), FakeGateway())
    transport = httpx.ASGITransport(app=app_module.app)
    async with httpx.AsyncClient(transport=transport, base_url="http://engine") as client:
        body = (await client.get("/health")).json()
    assert body["status"] == "ready"
    assert body["version"] == app_module.app.version
    assert body["answer_configured"] is True


def test_history_trimming_keeps_the_newest_turns():
    messages = [
        ChatMessage(role="user", content="a" * 4000),
        ChatMessage(role="assistant", content="b" * 4000),
        ChatMessage(role="user", content="latest question"),
    ]
    kept = trim_history(messages, 1100)
    assert kept[-1] == {"role": "user", "content": "latest question"}
    assert len(kept) == 2


def test_planner_json_tolerates_code_fences():
    assert json_object('```json\n{"selected_file_ids": ["x"]}\n```') == {"selected_file_ids": ["x"]}


@pytest.mark.parametrize(
    "url",
    [
        "http://gateway.example.test/v1",
        "http://203.0.113.10/v1",
        "https://gateway.example.test/api",
        "ftp://gateway.example.test/v1",
    ],
)
def test_gateway_url_must_be_https_v1_on_public_hosts(url):
    with pytest.raises(ValueError):
        AnswerSettings(base_url=url)


@pytest.mark.parametrize(
    "url",
    [
        "https://gateway.example.test/v1",
        "http://127.0.0.1:4000/v1",
        "http://10.1.2.3:4000/v1",
        "http://llm:8080/v1",
    ],
)
def test_gateway_url_allows_http_only_on_private_hosts(url):
    assert AnswerSettings(base_url=url).base_url == url


# --- Slack channel context (ADR-0010) -------------------------------------


def _context(*authors: str) -> list[dict[str, str]]:
    return [
        {"author": author, "text": f"{author} says something about the payload door"}
        for author in authors
    ]


@pytest.mark.anyio
async def test_answer_stream_renders_slack_context_once_before_the_history(monkeypatch):
    gateway = FakeGateway()
    status, events = await _stream(
        monkeypatch, FakeService(), gateway, context=_context("ada", "grace")
    )

    assert status == 200 and events[-1]["type"] == "answer"
    messages = gateway.requests[-1]["messages"]
    rendered = [m for m in messages if m["content"].startswith(CONTEXT_MARKER)]
    assert len(rendered) == 1
    # Order: answer rules, Drive evidence, Slack background, then the dialogue.
    assert messages[0]["content"].startswith("You are MHAB-GPT")
    assert messages[1]["content"].startswith(MARKER)
    assert messages.index(rendered[0]) == 2
    assert messages[-1] == {"role": "user", "content": "How heavy is the fill?"}
    # Chronological inside one message, and the background is never a source.
    body = rendered[0]["content"]
    assert body.index("ada") < body.index("grace")
    assert [s["url"] for s in events[-1]["sources"]] == ["https://drive.example.test/file-a"]


@pytest.mark.anyio
async def test_answer_stream_without_context_is_the_pre_adr_0010_payload(monkeypatch):
    gateway = FakeGateway()
    await _stream(monkeypatch, FakeService(), gateway)

    messages = gateway.requests[-1]["messages"]
    assert not any(m["content"].startswith(CONTEXT_MARKER) for m in messages)
    assert len(messages) == 3  # rules + evidence + the single question


def _planner_messages(gateway: FakeGateway) -> list[dict[str, str]]:
    """The messages of the planner call, which is not the last request."""
    return next(
        request["messages"]
        for request in gateway.requests
        if "retrieval planner" in request["messages"][0]["content"]
    )


@pytest.mark.anyio
async def test_planner_selects_files_with_the_slack_context_attached(monkeypatch):
    gateway = FakeGateway()
    status, events = await _stream(
        monkeypatch, FakeService(), gateway, context=_context("ada", "grace")
    )

    assert status == 200 and events[-1]["type"] == "answer"
    messages = _planner_messages(gateway)
    rendered = [m for m in messages if m["content"].startswith(CONTEXT_MARKER)]
    assert len(rendered) == 1, "the planner must receive the rendered background once"
    # Background before the question it clarifies; the payload stays last.
    assert messages.index(rendered[0]) == 1
    assert messages[-1]["role"] == "user" and "question" in messages[-1]["content"]
    assert "payload door" in rendered[0]["content"]


@pytest.mark.anyio
async def test_planner_without_context_is_the_pre_adr_0010_request(monkeypatch):
    gateway = FakeGateway()
    await _stream(monkeypatch, FakeService(), gateway)

    messages = _planner_messages(gateway)
    assert not any(m["content"].startswith(CONTEXT_MARKER) for m in messages)
    assert len(messages) == 2  # planner rules + the question and candidates


@pytest.mark.anyio
async def test_planner_gets_no_context_when_the_budget_is_zero(monkeypatch):
    gateway = FakeGateway()
    status, _events = await _stream(
        monkeypatch,
        FakeService(),
        gateway,
        context=_context("ada"),
        answer_settings=_answer_settings(context_token_budget=0),
    )

    assert status == 200
    messages = _planner_messages(gateway)
    assert not any(m["content"].startswith(CONTEXT_MARKER) for m in messages)


def test_slack_context_budget_keeps_the_newest_and_drops_the_oldest():
    context = _context(*[f"user-{index}" for index in range(12)])

    rendered = render_context(
        [SlackContextMessage(**item) for item in context], token_budget=120
    )

    assert rendered is not None
    assert "user-11" in rendered["content"]
    assert "user-0" not in rendered["content"]


def test_slack_context_is_skipped_when_the_budget_is_zero():
    context = [SlackContextMessage(author="ada", text="hello")]

    assert render_context(context, 0) is None
    assert render_context([], 1200) is None


def test_answer_request_still_accepts_a_payload_without_context():
    request = AnswerRequest.model_validate({"messages": [{"role": "user", "content": "hi"}]})

    assert request.context == []
    assert request.search == []


# --- Slack message search (ADR-0013) --------------------------------------


def _search(*authors: str) -> list[dict[str, str]]:
    return [
        {
            "author": author,
            "channel": "payload-log",
            "text": f"{author} described the payload door test",
        }
        for author in authors
    ]


@pytest.mark.anyio
async def test_answer_stream_renders_slack_search_after_the_context(monkeypatch):
    gateway = FakeGateway()
    status, events = await _stream(
        monkeypatch,
        FakeService(),
        gateway,
        context=_context("ada"),
        search=_search("grace", "horatio"),
    )

    assert status == 200 and events[-1]["type"] == "answer"
    messages = gateway.requests[-1]["messages"]
    rendered_search = [m for m in messages if m["content"].startswith(SEARCH_MARKER)]
    rendered_context = [m for m in messages if m["content"].startswith(CONTEXT_MARKER)]
    assert len(rendered_search) == 1 and len(rendered_context) == 1
    # Order: answer rules, Drive evidence, recent context, search, dialogue.
    assert messages[0]["content"].startswith("You are MHAB-GPT")
    assert messages[1]["content"].startswith(MARKER)
    assert messages.index(rendered_context[0]) == 2
    assert messages.index(rendered_search[0]) == 3
    assert messages[-1] == {"role": "user", "content": "How heavy is the fill?"}
    # Search lines carry the channel, and the hits are never Drive sources.
    body = rendered_search[0]["content"]
    assert "#payload-log grace" in body and "#payload-log horatio" in body
    assert [s["url"] for s in events[-1]["sources"]] == ["https://drive.example.test/file-a"]


@pytest.mark.anyio
async def test_answer_stream_without_search_is_the_pre_adr_0013_payload(monkeypatch):
    gateway = FakeGateway()
    await _stream(monkeypatch, FakeService(), gateway)

    messages = gateway.requests[-1]["messages"]
    assert not any(m["content"].startswith(SEARCH_MARKER) for m in messages)
    assert len(messages) == 3  # rules + evidence + the single question


@pytest.mark.anyio
async def test_planner_selects_files_with_the_slack_search_attached(monkeypatch):
    gateway = FakeGateway()
    status, events = await _stream(
        monkeypatch, FakeService(), gateway, search=_search("grace")
    )

    assert status == 200 and events[-1]["type"] == "answer"
    messages = _planner_messages(gateway)
    rendered = [m for m in messages if m["content"].startswith(SEARCH_MARKER)]
    assert len(rendered) == 1, "the planner must receive the rendered search once"
    assert messages.index(rendered[0]) == 1
    assert messages[-1]["role"] == "user" and "question" in messages[-1]["content"]
    assert "payload door test" in rendered[0]["content"]


@pytest.mark.anyio
async def test_planner_gets_no_search_when_the_budget_is_zero(monkeypatch):
    gateway = FakeGateway()
    status, _events = await _stream(
        monkeypatch,
        FakeService(),
        gateway,
        search=_search("grace"),
        answer_settings=_answer_settings(search_token_budget=0),
    )

    assert status == 200
    messages = _planner_messages(gateway)
    assert not any(m["content"].startswith(SEARCH_MARKER) for m in messages)


def test_slack_search_budget_keeps_the_most_relevant_and_drops_the_least():
    # The bot sends search hits most relevant first; the most relevant must survive.
    search = _search(*[f"user-{index}" for index in range(11, -1, -1)])

    rendered = render_search(
        [SlackSearchMessage(**item) for item in search], token_budget=120
    )

    assert rendered is not None
    assert "user-11" in rendered["content"]
    assert "user-0" not in rendered["content"]


def test_slack_search_is_skipped_when_the_budget_is_zero():
    search = [SlackSearchMessage(author="ada", channel="general", text="hello")]

    assert render_search(search, 0) is None
    assert render_search([], 1200) is None


@pytest.mark.anyio
async def test_zero_context_budget_disables_the_message_without_changing_answers(monkeypatch):
    gateway = FakeGateway()
    status, events = await _stream(
        monkeypatch,
        FakeService(),
        gateway,
        context=_context("ada"),
        answer_settings=_answer_settings(context_token_budget=0),
    )

    assert status == 200 and events[-1]["type"] == "answer"
    assert not any(m["content"].startswith(CONTEXT_MARKER) for m in gateway.requests[-1]["messages"])
