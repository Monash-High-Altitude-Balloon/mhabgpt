from io import BytesIO

from docx import Document
from openpyxl import Workbook
from pptx import Presentation

from mhab_drive_search.extract import DOCX, PPTX, XLSX, extract_text


def test_extract_docx_in_memory():
    document = Document()
    document.add_heading("Current procedure", level=1)
    document.add_paragraph("Use the newest approved checklist.")
    stream = BytesIO()
    document.save(stream)

    text = extract_text(stream.getvalue(), DOCX)

    assert "Current procedure" in text
    assert "newest approved checklist" in text


def test_extract_xlsx_in_memory():
    workbook = Workbook()
    worksheet = workbook.active
    worksheet.title = "Register"
    worksheet.append(["Document", "Status"])
    worksheet.append(["Emergency plan", "Current"])
    stream = BytesIO()
    workbook.save(stream)

    text = extract_text(stream.getvalue(), XLSX)

    assert "Sheet: Register" in text
    assert "Emergency plan | Current" in text


def test_extract_pptx_in_memory():
    presentation = Presentation()
    slide = presentation.slides.add_slide(presentation.slide_layouts[1])
    slide.shapes.title.text = "Induction"
    slide.placeholders[1].text = "Use the current site checklist"
    stream = BytesIO()
    presentation.save(stream)

    text = extract_text(stream.getvalue(), PPTX)

    assert "Slide 1" in text
    assert "current site checklist" in text
