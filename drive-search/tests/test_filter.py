import importlib.util
from pathlib import Path

import pytest


FILTER_PATH = Path(__file__).resolve().parents[2] / "customizations" / "drive_grounding_filter.py"
SPEC = importlib.util.spec_from_file_location("drive_grounding_filter", FILTER_PATH)
FILTER_MODULE = importlib.util.module_from_spec(SPEC)
assert SPEC and SPEC.loader
SPEC.loader.exec_module(FILTER_MODULE)


@pytest.fixture
def anyio_backend():
    return "asyncio"


def test_filter_accepts_compose_sidecar_url():
    valves = FILTER_MODULE.Filter.Valves(service_url="http://drive-search:8091")
    assert valves.service_url == "http://drive-search:8091"


@pytest.mark.parametrize(
    "url",
    [
        "https://drive-search:8091",
        "http://example.test:8091",
        "http://drive-search:8091/path",
        "http://user:password@drive-search:8091",
    ],
)
def test_filter_rejects_unapproved_sidecar_urls(url):
    with pytest.raises(Exception, match="loopback or Compose"):
        FILTER_MODULE.Filter.Valves(service_url=url)


class FakeResponse:
    def __init__(self, result, progress=None):
        self.result = result
        self.progress = progress or []

    def raise_for_status(self):
        return None

    async def aiter_lines(self):
        for event in self.progress:
            yield "data: " + FILTER_MODULE.json.dumps({"type": "progress", **event})
        yield "data: " + FILTER_MODULE.json.dumps(
            {"type": "result", "data": self.result}
        )


class FakeStream:
    def __init__(self, response):
        self.response = response

    async def __aenter__(self):
        return self.response

    async def __aexit__(self, *args):
        return None


class FakeClient:
    calls = []

    def __init__(self, **kwargs):
        self.kwargs = kwargs

    async def __aenter__(self):
        return self

    async def __aexit__(self, *args):
        return None

    def stream(self, method, url, **kwargs):
        assert method == "POST"
        assert kwargs["headers"]["Authorization"] == "Bearer test-service-token"
        self.calls.append((url, kwargs["json"]))
        if url.endswith("/candidates/stream"):
            return FakeStream(
                FakeResponse(
                    {
                        "root_folder_id": "fixed-root",
                        "refreshed_at": "2026-10-01T00:00:00Z",
                        "indexed_files": 20,
                        "indexed_folders": 4,
                        "candidates": [
                            {
                                "file_id": "procedure-v3",
                                "title": "Procedure v3",
                                "path": "MHAB/Operations/Procedure v3",
                                "mime_type": "text/plain",
                                "modified_time": "2026-09-30T00:00:00Z",
                                "size": 100,
                                "url": "https://drive.google.com/example",
                                "score": 10.0,
                            }
                        ],
                    },
                    [{"phase": "candidate_search", "candidate_files": 1}],
                )
            )
        assert url.endswith("/retrieve/selected/stream")
        assert kwargs["json"] == {
            "query": "current procedure",
            "file_ids": ["procedure-v3"],
        }
        return FakeStream(
            FakeResponse(
                {
                    "query": "current procedure",
                    "searched_at": "2026-10-01T00:00:00Z",
                    "root_folder_id": "fixed-root",
                    "sources": [
                        {
                            "title": "Procedure v3",
                            "modified_time": "2026-09-30T00:00:00Z",
                            "url": "https://drive.google.com/example",
                            "passages": [{"text": "Current evidence"}],
                        }
                    ],
                    "estimated_evidence_tokens": 20,
                    "notices": [],
                },
                [{"phase": "parsing", "parsed_files": 1, "total_files": 1}],
            )
        )


class FailingClient(FakeClient):
    def stream(self, method, url, **kwargs):
        raise FILTER_MODULE.httpx.ConnectError("sidecar unavailable")


class FollowupClient(FakeClient):
    calls = []

    def stream(self, method, url, **kwargs):
        self.calls.append((url, kwargs["json"]))
        if url.endswith("/candidates/stream"):
            candidates = [
                {
                    "file_id": file_id,
                    "title": file_id,
                    "path": f"MHAB/{file_id}",
                    "mime_type": "text/plain",
                    "modified_time": "2026-10-01T00:00:00Z",
                    "size": 10,
                    "url": f"https://drive.google.com/{file_id}",
                    "score": score,
                }
                for file_id, score in (("primary", 10.0), ("secondary", 9.0))
            ]
            return FakeStream(
                FakeResponse(
                    {
                        "root_folder_id": "fixed-root",
                        "refreshed_at": "2026-10-01T00:00:00Z",
                        "indexed_files": 2,
                        "indexed_folders": 1,
                        "candidates": candidates,
                    }
                )
            )
        file_id = kwargs["json"]["file_ids"][0]
        sources = [] if file_id == "primary" else [
            {
                "title": "secondary",
                "modified_time": "2026-10-01T00:00:00Z",
                "url": "https://drive.google.com/secondary",
                "passages": [{"text": "evidence"}],
            }
        ]
        return FakeStream(
            FakeResponse(
                {
                    "query": "current procedure",
                    "searched_at": "2026-10-01T00:00:00Z",
                    "root_folder_id": "fixed-root",
                    "sources": sources,
                    "estimated_evidence_tokens": 10 if sources else 0,
                    "notices": [],
                }
            )
        )


@pytest.mark.anyio
async def test_filter_replaces_old_evidence_and_injects_fresh_results(monkeypatch):
    FakeClient.calls = []
    monkeypatch.setattr(FILTER_MODULE.httpx, "AsyncClient", FakeClient)
    grounding_filter = FILTER_MODULE.Filter()
    grounding_filter.valves.service_token = "test-service-token"
    body = {
        "messages": [
            {"role": "system", "content": "Base system prompt"},
            {"role": "system", "content": f"{FILTER_MODULE.MARKER}\nstale evidence"},
            {"role": "user", "content": "current procedure"},
        ]
    }

    events = []

    async def emit(event):
        events.append(event)

    result = await grounding_filter.inlet(body, __event_emitter__=emit)
    rendered = "\n".join(str(message["content"]) for message in result["messages"])

    assert rendered.count(FILTER_MODULE.MARKER) == 1
    assert "stale evidence" not in rendered
    assert "Procedure v3" in rendered
    assert "https://drive.google.com/example" in rendered
    assert events[0]["data"] == {
        "action": "drive_search",
        "description": "Preparing MHAB Drive search",
        "done": False,
    }
    assert events[-1]["data"] == {
        "action": "drive_search",
        "description": "Searched MHAB Google Drive — 1 current source",
        "done": True,
    }
    assert [url.rsplit("/", 2)[-2:] for url, _ in FakeClient.calls] == [
        ["candidates", "stream"],
        ["selected", "stream"],
    ]


@pytest.mark.anyio
async def test_filter_fails_closed_when_sidecar_is_unavailable(monkeypatch):
    monkeypatch.setattr(FILTER_MODULE.httpx, "AsyncClient", FailingClient)
    grounding_filter = FILTER_MODULE.Filter()
    grounding_filter.valves.service_token = "test-service-token"

    events = []

    async def emit(event):
        events.append(event)

    with pytest.raises(RuntimeError, match="Mandatory MHAB Google Drive retrieval failed"):
        await grounding_filter.inlet(
            {"messages": [{"role": "user", "content": "current procedure"}]},
            __event_emitter__=emit,
        )
    assert events[-1]["data"]["description"] == "MHAB Google Drive search failed"
    assert events[-1]["data"]["done"] is True


def test_filter_discards_old_dialogue_outside_history_budget():
    grounding_filter = FILTER_MODULE.Filter()
    grounding_filter.valves.max_history_tokens = 1000
    messages = [
        {"role": "system", "content": "Base instructions"},
        {"role": "user", "content": "old context " * 1000},
        {"role": "assistant", "content": "old answer " * 1000},
        {"role": "user", "content": "new question"},
    ]

    trimmed = grounding_filter._clean_and_trim(messages)
    rendered = "\n".join(str(message["content"]) for message in trimmed)

    assert "Base instructions" in rendered
    assert "new question" in rendered
    assert "old context" not in rendered
    assert "old answer" not in rendered


def test_planner_json_parser_accepts_fenced_json():
    parsed = FILTER_MODULE.Filter._json_object(
        '```json\n{"selected_file_ids":["one"],"search_queries":["contacts"]}\n```'
    )
    assert parsed["selected_file_ids"] == ["one"]


@pytest.mark.anyio
async def test_filter_allows_only_one_followup_when_first_round_has_no_evidence(monkeypatch):
    FollowupClient.calls = []
    monkeypatch.setattr(FILTER_MODULE.httpx, "AsyncClient", FollowupClient)
    grounding_filter = FILTER_MODULE.Filter()
    grounding_filter.valves.service_token = "test-service-token"
    grounding_filter.valves.max_selected_files = 1

    result = await grounding_filter.inlet(
        {"messages": [{"role": "user", "content": "current procedure"}]}
    )
    rendered = str(result["messages"][0]["content"])
    selected_calls = [call for call in FollowupClient.calls if "/retrieve/selected/" in call[0]]

    assert len(selected_calls) == 2
    assert selected_calls[0][1]["file_ids"] == ["primary"]
    assert selected_calls[1][1]["file_ids"] == ["secondary"]
    assert "one additional retrieval round was used" in rendered
