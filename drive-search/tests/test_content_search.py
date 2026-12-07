import importlib.util
import threading
import time
from datetime import datetime, timezone
from pathlib import Path

import pytest

from mhab_drive_search.drive import DriveFile, DriveRepository
from mhab_drive_search.metadata import MetadataCandidate
from mhab_drive_search.service import RetrievalService
from mhab_drive_search.settings import Settings


FILTER_PATH = Path(__file__).resolve().parents[2] / "customizations" / "drive_grounding_filter.py"
SPEC = importlib.util.spec_from_file_location("drive_grounding_filter_content", FILTER_PATH)
FILTER_MODULE = importlib.util.module_from_spec(SPEC)
assert SPEC and SPEC.loader
SPEC.loader.exec_module(FILTER_MODULE)


@pytest.fixture
def anyio_backend():
    return "asyncio"


def _settings() -> Settings:
    return Settings(
        root_folder_id="root",
        client_secrets_path=Path("unused.json"),
        service_token="x" * 32,
        evidence_token_budget=2000,
        max_documents=5,
        max_file_bytes=1024 * 1024,
    )


def _file(file_id: str, name: str) -> DriveFile:
    return DriveFile(
        id=file_id,
        name=name,
        mime_type="text/plain",
        modified_time=datetime(2026, 11, 1, tzinfo=timezone.utc),
        parents=["root"],
        web_view_link=f"https://drive.google.com/{file_id}",
    )


def _candidate(file_id: str, title: str, score: float) -> MetadataCandidate:
    return MetadataCandidate(
        file_id=file_id,
        title=title,
        path=f"MHAB/{title}",
        mime_type="text/plain",
        modified_time="2026-11-01T00:00:00+00:00",
        size=None,
        url=f"https://drive.google.com/{file_id}",
        score=score,
    )


class ContentRepository:
    def __init__(self, files):
        self.files = {item.id: item for item in files}
        self.content_queries: list[list[str]] = []
        self.downloads: list[str] = []
        self.download_threads: set[int] = set()
        self._lock = threading.Lock()

    def content_search(self, queries):
        self.content_queries.append(list(queries))
        # "contacts" mentions the person; "outside" is not in the root.
        return {"contacts": (2, 13), "name-match": (1, 2), "outside": (2, 0)}

    def download(self, item, max_bytes):
        time.sleep(0.05)  # long enough for the pool to hand work to several threads
        with self._lock:
            self.downloads.append(item.id)
            self.download_threads.add(threading.get_ident())
        return f"{item.name}: Alex Example is the software lead. " .encode() * 20


class ContentMetadataIndex:
    def __init__(self, files):
        self.files = {item.id: item for item in files}

    def ensure_current(self, repository, progress=None):
        return None

    def search(self, queries, limit, exclude_ids):
        return [_candidate("name-match", "weight matrix", 20.0), _candidate("other", "Other", 5.0)]

    def candidates_for_ids(self, file_ids):
        known = {"contacts": _candidate("contacts", "Team Contacts 2026", 1.0)}
        return {file_id: known[file_id] for file_id in file_ids if file_id in known}

    def stats(self):
        return {"folders": 1, "files": 3}

    def get_files(self, file_ids):
        return [self.files[file_id] for file_id in file_ids if file_id in self.files]

    def newest_apparent_versions(self, files):
        return files, []


def _service(files):
    repository = ContentRepository(files)
    service = RetrievalService(_settings(), oauth=None, metadata_index=ContentMetadataIndex(files))
    service.repository = repository
    service.root_verified = True
    return service, repository


def test_content_hits_inside_root_join_and_lead_the_shortlist():
    service, repository = _service([])
    response = service.get_candidates(["who is Alex Example"], 50)
    ids = [item.file_id for item in response.candidates]
    assert repository.content_queries == [["who is Alex Example"]]
    assert "contacts" in ids  # a file found only by its content joins the shortlist
    assert ids.index("contacts") < ids.index("other")  # and outranks weak name candidates
    assert "outside" not in ids  # content hits outside the root are discarded
    name_match = next(item for item in response.candidates if item.file_id == "name-match")
    assert name_match.score > 20.0  # an existing candidate gains the content boost


def test_selected_files_download_in_parallel_and_reuse_cached_text():
    files = [_file(f"f{index}", f"Doc {index}") for index in range(4)]
    service, repository = _service(files)
    first = service.retrieve_selected("Alex Example", [item.id for item in files])
    assert sorted(repository.downloads) == ["f0", "f1", "f2", "f3"]
    assert len(repository.download_threads) > 1
    assert first.sources

    repository.downloads.clear()
    second = service.retrieve_selected("Alex Example", [item.id for item in files])
    assert repository.downloads == []  # unchanged files come from the memory cache
    assert [source.file_id for source in second.sources] == [source.file_id for source in first.sources]


def test_cache_refetches_a_file_when_its_modified_time_changes():
    original = _file("doc", "Doc")
    service, repository = _service([original])
    service.retrieve_selected("Alex Example", ["doc"])
    edited = _file("doc", "Doc")
    edited.modified_time = datetime(2026, 12, 1, tzinfo=timezone.utc)
    service.metadata_index.files["doc"] = edited
    repository.downloads.clear()
    service.retrieve_selected("Alex Example", ["doc"])
    assert repository.downloads == ["doc"]
    assert len(service._text_cache) == 1


class FakeListRequest:
    def __init__(self, payload):
        self.payload = payload

    def execute(self, num_retries=0):
        return self.payload


class FakeContentFiles:
    def __init__(self):
        self.calls = []
        self.lock = threading.Lock()

    def list(self, **kwargs):
        with self.lock:
            self.calls.append(kwargs)
        return FakeListRequest(
            {
                "files": [
                    {"id": "lock", "name": "~$Contacts.xlsx", "mimeType": "text/plain"},
                    {"id": "contacts", "name": "Contacts", "mimeType": "text/plain"},
                ]
            }
        )


class FakeContentApi:
    def __init__(self):
        self.files_resource = FakeContentFiles()

    def files(self):
        return self.files_resource


def test_drive_content_search_builds_full_text_queries_and_skips_lock_files():
    repository = DriveRepository.__new__(DriveRepository)
    repository.api = FakeContentApi()
    repository.root_drive_id = None
    hits = repository.content_search(["Who is Alex Example?"])
    queries = sorted(call["q"] for call in repository.api.files_resource.calls)
    assert queries == [
        "(fullText contains 'alex' and fullText contains 'example') and trashed = false",
        "(fullText contains 'alex' or fullText contains 'example') and trashed = false",
    ]
    assert all(call["corpora"] == "user" for call in repository.api.files_resource.calls)
    assert hits == {"contacts": (2, 1)}


class PlannerRequest:
    class state:
        pass


@pytest.mark.anyio
async def test_planner_requests_no_reasoning_and_answer_effort_is_optional(monkeypatch):
    captured = {}

    async def fake_generate(request, form_data, user, bypass_filter=False, bypass_system_prompt=False):
        captured.update(form_data)
        return {"choices": [{"message": {"content": '{"selected_file_ids":["a"],"search_queries":[]}'}}]}

    import sys
    import types

    chat = types.ModuleType("open_webui.utils.chat")
    chat.generate_chat_completion = fake_generate
    models = types.ModuleType("open_webui.models.models")
    users = types.ModuleType("open_webui.models.users")

    class _Models:
        @staticmethod
        async def get_model_by_id(model_id):
            return types.SimpleNamespace(base_model_id="qwen-flash-next")

    class _Users:
        @staticmethod
        async def get_user_by_id(user_id):
            return types.SimpleNamespace(id=user_id)

    models.Models = _Models
    users.Users = _Users
    for name, module in {
        "open_webui": types.ModuleType("open_webui"),
        "open_webui.utils": types.ModuleType("open_webui.utils"),
        "open_webui.models": types.ModuleType("open_webui.models"),
        "open_webui.utils.chat": chat,
        "open_webui.models.models": models,
        "open_webui.models.users": users,
    }.items():
        monkeypatch.setitem(sys.modules, name, module)

    grounding_filter = FILTER_MODULE.Filter()
    selected, _ = await grounding_filter._plan_files(
        "question",
        [{"file_id": "a", "title": "A"}],
        {"model": "mhab-gpt"},
        PlannerRequest(),
        {"id": "user"},
    )
    assert selected == ["a"]
    assert captured["reasoning_effort"] == "none"
    assert captured["model"] == "qwen-flash-next"

    assert grounding_filter.valves.answer_reasoning_effort == "low"


@pytest.mark.anyio
async def test_answer_reasoning_valve_sets_effort_without_overriding_the_client(monkeypatch):
    grounding_filter = FILTER_MODULE.Filter()
    grounding_filter.valves.service_token = "test-service-token"

    async def fake_stream(client, path, payload, progress_state):
        if path.startswith("/candidates"):
            return {"candidates": []}
        return {"sources": []}

    monkeypatch.setattr(grounding_filter, "_stream_sidecar", fake_stream)
    body = {"messages": [{"role": "user", "content": "q"}]}
    result = await grounding_filter.inlet(body)
    assert result["reasoning_effort"] == "low"
    explicit = {"messages": [{"role": "user", "content": "q"}], "reasoning_effort": "xhigh"}
    assert (await grounding_filter.inlet(explicit))["reasoning_effort"] == "xhigh"
