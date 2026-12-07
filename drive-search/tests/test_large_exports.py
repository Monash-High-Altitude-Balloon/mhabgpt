import json
from datetime import datetime, timezone
from pathlib import Path

import httplib2
import pytest
from googleapiclient.errors import HttpError

from mhab_drive_search.drive import DriveAccessError, DriveFile, DriveRepository, _ExportTooLarge
from mhab_drive_search.extract import GOOGLE_DOC, GOOGLE_SHEET, GOOGLE_SLIDE
from mhab_drive_search.service import RetrievalService
from mhab_drive_search.settings import Settings

LIMIT = 1024 * 1024


def _file(mime: str, size: int | None, name: str = "Minutes") -> DriveFile:
    return DriveFile(
        id="file", name=name, mime_type=mime,
        modified_time=datetime(2026, 12, 1, tzinfo=timezone.utc),
        parents=["root"], web_view_link="https://drive.google.com/file", size=size,
    )


def _http_error(status: int, reason: str) -> HttpError:
    content = json.dumps({"error": {"code": status, "errors": [{"reason": reason}]}}).encode()
    return HttpError(httplib2.Response({"status": status}), content)


def _repository(transfer) -> DriveRepository:
    repository = DriveRepository.__new__(DriveRepository)
    repository._transfer = transfer
    return repository


def test_exported_docs_ignore_drive_stored_size_but_native_files_do_not():
    calls = []

    def transfer(item, export_mime, max_bytes):
        calls.append(export_mime)
        return b"meeting text"

    repository = _repository(transfer)
    doc = _file(GOOGLE_DOC, size=50 * LIMIT)  # images inflate the stored size
    assert repository.fetch_text(doc, LIMIT) == ("meeting text", None)
    assert calls == ["text/plain"]
    with pytest.raises(DriveAccessError, match="download limit"):
        repository.download(_file("application/pdf", size=50 * LIMIT), LIMIT)


class _Exec:
    def __init__(self, value):
        self.value = value

    def execute(self, num_retries=0):
        if isinstance(self.value, Exception):
            raise self.value
        return self.value


class FakeSheets:
    def __init__(self, fail=False):
        self.fail = fail
        self.ranges = []

    def spreadsheets(self):
        return self

    def values(self):
        return self

    def get(self, **kwargs):
        if self.fail:
            return _Exec(_http_error(403, "SERVICE_DISABLED"))
        return _Exec({"sheets": [
            {"properties": {"title": "Index", "sheetType": "GRID"}},
            {"properties": {"title": "Meeting 'Oct'", "sheetType": "GRID"}},
            {"properties": {"title": "Chart", "sheetType": "OBJECT"}},
        ]})

    def batchGet(self, **kwargs):
        self.ranges.append(kwargs["ranges"])
        return _Exec({"valueRanges": [
            {"values": [["Date", "Topic"], ["2026-10-01", "Launch"]]},
            {"values": [["Attendees"], ["Alex Example"], [""]]},
        ]})


def _too_large_then(fallback):
    def transfer(item, export_mime, max_bytes):
        if export_mime == "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet":
            raise _ExportTooLarge(item.id)
        if export_mime == "application/vnd.openxmlformats-officedocument.presentationml.presentation":
            raise _ExportTooLarge(item.id)
        return fallback[export_mime]
    return transfer


def test_large_sheet_reads_every_grid_tab_through_the_sheets_api():
    repository = _repository(_too_large_then({}))
    repository.sheets_api = FakeSheets()
    text, notice = repository.fetch_text(_file(GOOGLE_SHEET, size=72 * LIMIT), LIMIT)
    assert notice is None
    assert repository.sheets_api.ranges == [["'Index'", "'Meeting ''Oct'''"]]
    assert text.splitlines() == [
        "Sheet: Index", "Date | Topic", "2026-10-01 | Launch",
        "Sheet: Meeting 'Oct'", "Attendees", "Alex Example",
    ]


def test_large_sheet_falls_back_to_first_tab_csv_with_a_notice():
    repository = _repository(_too_large_then({"text/csv": b"Date,Topic\r\n2026-10-01,Launch\r\n,\r\n"}))
    repository.sheets_api = FakeSheets(fail=True)
    text, notice = repository.fetch_text(_file(GOOGLE_SHEET, size=72 * LIMIT), LIMIT)
    assert text == "Date | Topic\n2026-10-01 | Launch"
    assert "first tab" in notice


def test_large_presentation_falls_back_to_plain_text_export():
    repository = _repository(_too_large_then({"text/plain": b"Slide text"}))
    assert repository.fetch_text(_file(GOOGLE_SLIDE, size=None), LIMIT) == ("Slide text", None)


def test_sheets_text_respects_the_download_limit():
    repository = _repository(_too_large_then({}))
    repository.sheets_api = FakeSheets()
    with pytest.raises(DriveAccessError, match="download limit"):
        repository.fetch_text(_file(GOOGLE_SHEET, size=None), 20)


class NoticeRepository:
    def __init__(self):
        self.calls = 0

    def fetch_text(self, item, max_bytes):
        self.calls += 1
        return "Alex Example attended the launch meeting. " * 30, "Only the first tab of 'Minutes' could be read."


class NoticeMetadata:
    def __init__(self, item):
        self.item = item

    def ensure_current(self, repository, progress=None):
        return None

    def get_files(self, file_ids):
        return [self.item]

    def newest_apparent_versions(self, files):
        return files, []


def test_partial_coverage_notice_reaches_the_response_and_survives_the_cache():
    item = _file("text/plain", size=10)
    settings = Settings(root_folder_id="root", client_secrets_path=Path("unused.json"),
                        service_token="x" * 32, max_file_bytes=LIMIT)
    repository = NoticeRepository()
    service = RetrievalService(settings, oauth=None, metadata_index=NoticeMetadata(item))
    service.repository = repository
    service.root_verified = True
    for _ in range(2):
        response = service.retrieve_selected("Alex Example", ["file"])
        assert any("first tab" in notice for notice in response.notices)
        assert response.sources
    assert repository.calls == 1
