from datetime import datetime, timezone
from pathlib import Path

import pytest

from mhab_drive_search.drive import DriveFile, DriveRepository
from mhab_drive_search.metadata import MetadataCandidate
from mhab_drive_search.service import InvalidSelectionError, RetrievalService
from mhab_drive_search.settings import Settings


def _file(file_id: str, name: str, year: int, relevance: float) -> DriveFile:
    return DriveFile(
        id=file_id,
        name=name,
        mime_type="text/plain",
        modified_time=datetime(year, 1, 1, tzinfo=timezone.utc),
        parents=["root"],
        web_view_link=f"https://drive.google.com/{file_id}",
        relevance=relevance,
    )


class FakeRepository:
    def __init__(self):
        self.older = _file("old", "Emergency Plan v2.txt", 2025, 8.0)
        self.newer = _file("new", "Emergency Plan v3 FINAL.txt", 2026, 8.0)
        self.downloaded: list[str] = []

    def search(self, query: str, candidate_limit: int, progress=None):
        assert query == "current emergency evacuation exit"
        assert candidate_limit == 40
        if progress:
            progress(
                {
                    "phase": "searching_index",
                    "completed_searches": 1,
                    "total_searches": 1,
                    "candidate_files": 2,
                }
            )
        return [self.older, self.newer]

    def select_latest_versions(self, candidates):
        return DriveRepository.select_latest_versions(candidates)

    def download(self, item: DriveFile, max_bytes: int):
        assert max_bytes == 1024 * 1024
        self.downloaded.append(item.id)
        return (
            ("Emergency evacuation uses the signed north exit. " * 800)
            + "This is the current approved evacuation wording."
        ).encode()


class FakeMetadataIndex:
    def __init__(self, files):
        self.files = {item.id: item for item in files}
        self.ensure_calls = 0

    def ensure_current(self, repository, progress=None):
        self.ensure_calls += 1
        if progress:
            progress({"phase": "metadata_changes", "changed_files": 0})

    def search(self, queries, limit, exclude_ids):
        return [
            MetadataCandidate(
                file_id=item.id,
                title=item.name,
                path=f"MHAB/Operations/{item.name}",
                mime_type=item.mime_type,
                modified_time=item.modified_time.isoformat(),
                size=item.size,
                url=item.web_view_link,
                score=20.0,
            )
            for item in self.files.values()
            if item.id not in exclude_ids
        ][:limit]

    def stats(self):
        return {"folders": 10, "files": len(self.files)}

    def get_files(self, file_ids):
        return [self.files[file_id] for file_id in file_ids if file_id in self.files]

    def newest_apparent_versions(self, files):
        return files, []


def test_end_to_end_retrieval_selects_latest_and_obeys_budget():
    settings = Settings(
        root_folder_id="root",
        client_secrets_path=Path("unused.json"),
        service_token="x" * 32,
        evidence_token_budget=1000,
        max_documents=5,
        max_passages=8,
        max_file_bytes=1024 * 1024,
    )
    repository = FakeRepository()
    service = RetrievalService(settings, oauth=None)
    service.repository = repository
    service.root_verified = True

    progress = []
    response = service.retrieve(
        "current emergency evacuation exit",
        progress.append,
    )

    assert repository.downloaded == ["new"]
    assert response.sources
    assert response.sources[0].file_id == "new"
    assert response.sources[0].url == "https://drive.google.com/new"
    assert "Newest of 2 apparent versions" in response.sources[0].freshness_note
    assert response.estimated_evidence_tokens <= 1000
    assert sum(len(source.passages) for source in response.sources) <= 8
    assert any("newest of 2 apparent versions" in notice.lower() for notice in response.notices)
    assert progress[0] == {"phase": "starting"}
    assert any(
        event.get("phase") == "searching_index" and event.get("candidate_files") == 2
        for event in progress
    )
    assert any(
        event.get("phase") == "parsing" and event.get("parsed_files") == 1
        for event in progress
    )
    assert progress[-1] == {
        "phase": "complete",
        "parsed_files": 1,
        "total_files": 1,
        "current_file": None,
    }


def test_hierarchical_candidates_and_selected_retrieval_validate_scope():
    settings = Settings(
        root_folder_id="root",
        client_secrets_path=Path("unused.json"),
        service_token="x" * 32,
        evidence_token_budget=1000,
        max_documents=5,
        max_file_bytes=1024 * 1024,
    )
    repository = FakeRepository()
    metadata = FakeMetadataIndex([repository.newer])
    service = RetrievalService(settings, oauth=None, metadata_index=metadata)
    service.repository = repository
    service.root_verified = True

    candidates = service.get_candidates(["evacuation plan"], 50)
    assert candidates.indexed_files == 1
    assert candidates.candidates[0].file_id == "new"

    response = service.retrieve_selected("evacuation plan", ["new"])
    assert repository.downloaded == ["new"]
    assert response.sources[0].file_id == "new"
    assert metadata.ensure_calls == 2

    with pytest.raises(InvalidSelectionError, match="configured Drive root"):
        service.retrieve_selected("evacuation plan", ["outside-root"])
