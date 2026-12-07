from datetime import datetime, timezone
from pathlib import Path

import httpx
import json
import pytest

import mhab_drive_search.app as app_module
from mhab_drive_search.schemas import CandidateResponse, RetrieveResponse
from mhab_drive_search.settings import Settings


class FakeRetrievalService:
    root_verified = True

    def retrieve(self, query: str, progress=None):
        if progress:
            progress({"phase": "searching_index", "completed_searches": 0, "total_searches": 1, "candidate_files": 0})
            progress({"phase": "parsing", "parsed_files": 0, "total_files": 1, "current_file": "Procedure.txt"})
            progress({"phase": "parsing", "parsed_files": 1, "total_files": 1, "current_file": "Procedure.txt"})
        return RetrieveResponse(
            query=query,
            searched_at=datetime.now(timezone.utc),
            root_folder_id="fixed-root",
            sources=[],
            estimated_evidence_tokens=0,
            notices=["No matching content."],
        )

    def get_candidates(self, queries, limit, exclude_file_ids, progress=None):
        if progress:
            progress({"phase": "candidate_search", "candidate_files": 0, "indexed_files": 30, "indexed_folders": 5})
        return CandidateResponse(
            root_folder_id="fixed-root",
            refreshed_at=datetime.now(timezone.utc),
            indexed_files=30,
            indexed_folders=5,
            candidates=[],
        )

    def retrieve_selected(self, query, file_ids, progress=None):
        return self.retrieve(query, progress)


@pytest.fixture
def anyio_backend():
    return "asyncio"


@pytest.mark.anyio
async def test_retrieve_endpoint_requires_bearer_and_returns_schema(monkeypatch):
    token = "t" * 48
    settings = Settings(
        root_folder_id="fixed-root",
        client_secrets_path=Path("unused.json"),
        service_token=token,
    )
    monkeypatch.setattr(app_module, "get_settings", lambda: settings)
    app_module.app.state.retrieval_service = FakeRetrievalService()
    transport = httpx.ASGITransport(app=app_module.app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        unauthenticated = await client.post("/retrieve", json={"query": "leave procedure"})
        authenticated = await client.post(
            "/retrieve",
            headers={"Authorization": f"Bearer {token}"},
            json={"query": "leave procedure"},
        )

    assert unauthenticated.status_code == 401
    assert authenticated.status_code == 200
    assert authenticated.json()["root_folder_id"] == "fixed-root"
    assert authenticated.json()["query"] == "leave procedure"
    del app_module.app.state.retrieval_service


@pytest.mark.anyio
async def test_streaming_retrieval_emits_progress_and_result(monkeypatch):
    token = "t" * 48
    settings = Settings(
        root_folder_id="fixed-root",
        client_secrets_path=Path("unused.json"),
        service_token=token,
    )
    monkeypatch.setattr(app_module, "get_settings", lambda: settings)
    app_module.app.state.retrieval_service = FakeRetrievalService()
    transport = httpx.ASGITransport(app=app_module.app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        async with client.stream(
            "POST",
            "/retrieve/stream",
            headers={"Authorization": f"Bearer {token}"},
            json={"query": "leave procedure"},
        ) as response:
            events = [
                json.loads(line[5:].strip())
                async for line in response.aiter_lines()
                if line.startswith("data:")
            ]

    assert response.status_code == 200
    assert events[0] == {
        "type": "progress",
        "phase": "searching_index",
        "completed_searches": 0,
        "total_searches": 1,
        "candidate_files": 0,
    }
    assert any(
        event.get("type") == "progress" and event.get("parsed_files") == 1
        for event in events
    )
    assert events[-1]["type"] == "result"
    assert events[-1]["data"]["root_folder_id"] == "fixed-root"
    del app_module.app.state.retrieval_service


@pytest.mark.anyio
async def test_hierarchical_stream_endpoints(monkeypatch):
    token = "t" * 48
    settings = Settings(
        root_folder_id="fixed-root",
        client_secrets_path=Path("unused.json"),
        service_token=token,
    )
    monkeypatch.setattr(app_module, "get_settings", lambda: settings)
    app_module.app.state.retrieval_service = FakeRetrievalService()
    transport = httpx.ASGITransport(app=app_module.app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        candidates_response = await client.post(
            "/candidates",
            headers={"Authorization": f"Bearer {token}"},
            json={"queries": ["contacts"], "limit": 50},
        )
        selected_response = await client.post(
            "/retrieve/selected",
            headers={"Authorization": f"Bearer {token}"},
            json={"query": "contacts", "file_ids": ["file-1"]},
        )

    assert candidates_response.status_code == 200
    assert candidates_response.json()["indexed_files"] == 30
    assert selected_response.status_code == 200
    assert selected_response.json()["root_folder_id"] == "fixed-root"
    del app_module.app.state.retrieval_service
