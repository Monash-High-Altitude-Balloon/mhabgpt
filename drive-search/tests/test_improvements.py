from datetime import datetime, timezone
from io import BytesIO
from pathlib import Path
import time

from pptx import Presentation
from pptx.util import Inches
from pypdf import PdfWriter

from mhab_drive_search import app as app_module
from mhab_drive_search import extract as extract_module
from mhab_drive_search.drive import DriveFile, DriveRepository, _ExportTooLarge
from mhab_drive_search.extract import GOOGLE_SHEET, PDF, PPTX, extract_text
from mhab_drive_search.metadata import MetadataIndex
from mhab_drive_search.ranking import chunk_text, rank_chunks
from mhab_drive_search.service import RetrievalService
from mhab_drive_search.settings import Settings


def _file(file_id: str, mime: str, name: str = "Doc") -> DriveFile:
    return DriveFile(
        id=file_id,
        name=name,
        mime_type=mime,
        modified_time=datetime(2026, 12, 7, tzinfo=timezone.utc),
        parents=["root"],
        web_view_link=f"https://drive.google.com/{file_id}",
        size=1024,
    )


def test_transfer_uses_single_request_chunk_size(monkeypatch):
    captured = {}

    class FakeDownloader:
        def __init__(self, fh, request, chunksize):
            captured["chunksize"] = chunksize
            self.fh = fh

        def next_chunk(self):
            self.fh.write(b"hello")
            return None, True

    class FakeFiles:
        def get_media(self, **kwargs):
            return object()

    class FakeApi:
        def files(self):
            return FakeFiles()

    monkeypatch.setattr("mhab_drive_search.drive.MediaIoBaseDownload", FakeDownloader)
    repo = DriveRepository.__new__(DriveRepository)
    repo.api = FakeApi()

    data = repo._transfer(_file("f1", "application/pdf"), None, 20 * 1024 * 1024)
    assert data == b"hello"
    assert captured["chunksize"] == 20 * 1024 * 1024


def test_oversized_export_is_remembered_for_same_modified_time():
    export_calls = 0

    def transfer(item, export_mime, max_bytes):
        nonlocal export_calls
        export_calls += 1
        if export_mime == "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet":
            raise _ExportTooLarge(item.id)
        return b"Date,Topic\n2026-12-07,Launch\n"

    class FailSheets:
        def spreadsheets(self):
            return self

        def get(self, **kwargs):
            import httplib2
            from googleapiclient.errors import HttpError

            class _Exec:
                def execute(self, num_retries=0):
                    raise HttpError(httplib2.Response({"status": 403}), b"{}")

            return _Exec()

    repo = DriveRepository.__new__(DriveRepository)
    repo._transfer = transfer
    repo.sheets_api = FailSheets()
    sheet = _file("big-sheet", GOOGLE_SHEET, "Meeting Minutes")

    first_text, first_notice = repo.fetch_text(sheet, 1024 * 1024)
    second_text, second_notice = repo.fetch_text(sheet, 1024 * 1024)

    assert first_text == second_text
    assert first_notice and second_notice
    # First call: 1 failed XLSX export + 1 CSV fallback. Second call: CSV directly (skips doomed XLSX).
    assert export_calls == 3


def test_extract_pptx_includes_tables_and_speaker_notes():
    presentation = Presentation()
    slide = presentation.slides.add_slide(presentation.slide_layouts[5])
    slide.shapes.title.text = "Payload Specs"
    table = slide.shapes.add_table(2, 2, Inches(1), Inches(2), Inches(4), Inches(1)).table
    table.cell(0, 0).text = "Camera"
    table.cell(0, 1).text = "Sensor"
    table.cell(1, 0).text = "Apollo 428M"
    table.cell(1, 1).text = "IMX428"
    slide.notes_slide.notes_text_frame.text = "Confirm lens focus before launch."

    stream = BytesIO()
    presentation.save(stream)

    text = extract_text(stream.getvalue(), PPTX)
    assert "Slide 1" in text
    assert "Payload Specs" in text
    assert "Camera | Sensor" in text
    assert "Apollo 428M | IMX428" in text
    assert "Notes: Confirm lens focus before launch." in text


def test_extract_pdf_includes_page_markers_and_supports_fallback(monkeypatch):
    writer = PdfWriter()
    writer.add_blank_page(width=200, height=200)
    stream = BytesIO()
    writer.write(stream)
    pdf_bytes = stream.getvalue()

    # Blank PDF returns empty string without error on both paths.
    assert extract_text(pdf_bytes, PDF) == ""

    # Fallback path when pypdfium2 raises.
    class BrokenPdfium:
        @staticmethod
        def PdfDocument(data):
            raise RuntimeError("boom")

    monkeypatch.setattr(extract_module, "pypdfium2", BrokenPdfium)
    assert extract_text(pdf_bytes, PDF) == ""


def test_chunk_text_preserves_sheet_and_column_headers():
    rows = [f"Member {i} | Division {i % 3} | member{i}@example.org" for i in range(1, 120)]
    text = "Sheet: Contacts\nName | Division | Email\n" + "\n".join(rows)

    chunks = chunk_text(text, target_tokens=120, overlap_tokens=10)
    assert len(chunks) > 2
    for chunk in chunks:
        assert chunk.startswith("Sheet: Contacts\nName | Division | Email\n")


def test_rank_chunks_handles_stems_part_numbers_and_phrases():
    chunks = [
        "General mechanical notes about aluminum brackets and fasteners.",
        "The flight batteries supply 14.8V regulated power to the IMX428-A camera board.",
        "Battery thermal notes without the target phrase.",
    ]
    ranked = rank_chunks("flight battery IMX428", chunks)
    assert "IMX428-A" in ranked[0][1]

    phrase_chunks = [
        "Thermal runaway happens when control is lost on the launch pad.",
        "The thermal control handbook specifies radiator emissivity.",
    ]
    phrase_ranked = rank_chunks("thermal control handbook", phrase_chunks)
    assert "thermal control handbook" in phrase_ranked[0][1].lower()


def test_metadata_ensure_current_deduplicates_within_sync_window(tmp_path):
    index = MetadataIndex(tmp_path / "metadata.sqlite3", "root", min_sync_interval_seconds=60.0)
    with index._connect() as connection:
        index._upsert(
            connection,
            {
                "id": "root",
                "name": "MHAB",
                "mime_type": "application/vnd.google-apps.folder",
                "modified_time": "2026-12-01T00:00:00Z",
                "parent_id": None,
                "path": "MHAB",
                "size": None,
                "web_view_link": "https://drive.google.com/root",
                "is_folder": 1,
            },
        )
        index._set_state(connection, "root_folder_id", "root")
        index._set_state(connection, "changes_page_token", "tok-1")

    calls = 0

    class _Exec:
        def execute(self):
            return {"newStartPageToken": "tok-2", "changes": []}

    class _Changes:
        def list(self, **kwargs):
            nonlocal calls
            calls += 1
            return _Exec()

    class _Api:
        def changes(self):
            return _Changes()

    class _Repo:
        api = _Api()

    progress = []
    index.ensure_current(_Repo(), progress.append)
    index.ensure_current(_Repo(), progress.append)
    assert calls == 1
    assert progress[-1].get("cached") is True

    index.ensure_current(_Repo(), progress.append, force=True)
    assert calls == 2


def test_round_timeout_returns_fast_documents_without_blocking():
    fast = _file("fast", "text/plain", "Fast Notes")
    slow = _file("slow", "text/plain", "Hung Handbook")

    class SlowRepo:
        def fetch_text(self, item, max_bytes):
            if item.id == "slow":
                time.sleep(2.0)
                return "Too late", None
            return "Flight controller uses STM32H7 with dual redundant telemetry.", None

    class SimpleMeta:
        def ensure_current(self, repository, progress=None):
            return None

        def get_files(self, file_ids):
            mapping = {"fast": fast, "slow": slow}
            return [mapping[fid] for fid in file_ids if fid in mapping]

        def newest_apparent_versions(self, files):
            return files, []

    settings = Settings(
        root_folder_id="root",
        client_secrets_path=Path("unused.json"),
        service_token="x" * 32,
        max_file_bytes=1024 * 1024,
    )
    service = RetrievalService(
        settings,
        oauth=None,
        metadata_index=SimpleMeta(),
        download_round_timeout_seconds=0.15,
    )
    service.repository = SlowRepo()
    service.root_verified = True

    started = time.monotonic()
    response = service.retrieve_selected("STM32H7 telemetry", ["fast", "slow"])
    elapsed = time.monotonic() - started

    assert elapsed < 1.0
    assert [s.file_id for s in response.sources] == ["fast"]
    assert any("Timed out reading 'Hung Handbook'" in n for n in response.notices)


def test_fastapi_app_reports_current_version():
    expected = (Path(__file__).resolve().parents[2] / "VERSION").read_text(encoding="utf-8").strip()
    assert app_module.app.version == expected
