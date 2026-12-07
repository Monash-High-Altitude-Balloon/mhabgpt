from __future__ import annotations

import csv
import io
from html.parser import HTMLParser

from docx import Document
from openpyxl import load_workbook
from pptx import Presentation
from pypdf import PdfReader


GOOGLE_DOC = "application/vnd.google-apps.document"
GOOGLE_SHEET = "application/vnd.google-apps.spreadsheet"
GOOGLE_SLIDE = "application/vnd.google-apps.presentation"

DOCX = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
PPTX = "application/vnd.openxmlformats-officedocument.presentationml.presentation"
PDF = "application/pdf"


EXPORT_MIME_TYPES = {
    GOOGLE_DOC: "text/plain",
    GOOGLE_SHEET: XLSX,
    GOOGLE_SLIDE: PPTX,
}

SUPPORTED_MIME_TYPES = {
    *EXPORT_MIME_TYPES,
    PDF,
    DOCX,
    XLSX,
    PPTX,
    "text/plain",
    "text/csv",
    "text/tab-separated-values",
    "text/html",
    "application/json",
    "application/rtf",
}


class ExtractionError(RuntimeError):
    pass


class _HTMLTextExtractor(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.parts: list[str] = []

    def handle_data(self, data: str) -> None:
        if data.strip():
            self.parts.append(data.strip())


def extract_text(data: bytes, mime_type: str) -> str:
    effective_type = EXPORT_MIME_TYPES.get(mime_type, mime_type)
    try:
        if effective_type == PDF:
            return "\n\n".join(page.extract_text() or "" for page in PdfReader(io.BytesIO(data)).pages)
        if effective_type == DOCX:
            document = Document(io.BytesIO(data))
            parts = [paragraph.text for paragraph in document.paragraphs if paragraph.text.strip()]
            for table in document.tables:
                for row in table.rows:
                    parts.append(" | ".join(cell.text.strip() for cell in row.cells))
            return "\n".join(parts)
        if effective_type == XLSX:
            workbook = load_workbook(io.BytesIO(data), read_only=True, data_only=True)
            parts: list[str] = []
            for worksheet in workbook.worksheets:
                parts.append(f"Sheet: {worksheet.title}")
                for row in worksheet.iter_rows(values_only=True):
                    values = [str(value) if value is not None else "" for value in row]
                    if any(values):
                        parts.append(" | ".join(values))
            workbook.close()
            return "\n".join(parts)
        if effective_type == PPTX:
            presentation = Presentation(io.BytesIO(data))
            parts = []
            for number, slide in enumerate(presentation.slides, start=1):
                parts.append(f"Slide {number}")
                for shape in slide.shapes:
                    if hasattr(shape, "text") and shape.text.strip():
                        parts.append(shape.text.strip())
            return "\n".join(parts)
        if effective_type == "text/html":
            parser = _HTMLTextExtractor()
            parser.feed(data.decode("utf-8", errors="replace"))
            return "\n".join(parser.parts)
        return data.decode("utf-8", errors="replace")
    except Exception as exc:
        raise ExtractionError(f"could not extract {mime_type}") from exc

