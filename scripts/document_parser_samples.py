"""Synthetic documents for parser and ingestion verification."""

import io

from docx import Document
from reportlab.pdfgen import canvas

FACT = "ZX-81"

SCAN_LINES = (
    "Maintenance instructions for the ZX-81 module",
    "Disconnect the main power supply before opening the enclosure.",
    "Replace the module every thirty days and record the date.",
    "Use the standard connector and tighten the screws by hand.",
    "Report an abnormal voltage reading to the maintenance team.",
    "Verify all indicators before returning the equipment to service.",
)

def continued_table_pdf(*, shift_second_divider=False):
    from reportlab.platypus import Table, TableStyle

    stream = io.BytesIO()
    pdf = canvas.Canvas(stream, pagesize=(600, 800))
    for caption, model, interval, y in (
        ('Table 1. Service intervals', FACT, '30 days', 40),
        ('Table 1. Service intervals (continued)', 'ZX-82', '60 days', 690),
    ):
        pdf.drawString(40, y + 57, caption)
        widths = [220, 100] if shift_second_divider and y == 690 else [160, 160]
        table = Table([['Equipment', 'Interval'], [model, interval]],
                      colWidths=widths, rowHeights=24)
        table.setStyle(TableStyle([('GRID', (0, 0), (-1, -1), 1, 'black')]))
        table.wrapOn(pdf, 320, 48)
        table.drawOn(pdf, 40, y)
        pdf.showPage()
    pdf.save()
    return stream.getvalue()


def samples():
    from pptx import Presentation

    office = Document()
    office.add_heading("Maintenance instructions", level=1)
    office.add_paragraph(f"Replace the {FACT} module every thirty days.")
    stream = io.BytesIO()
    office.save(stream)
    yield "docx", stream.getvalue()
    stream = io.BytesIO()
    pdf = canvas.Canvas(stream)
    for index, line in enumerate(SCAN_LINES):
        pdf.drawString(45, 780 - index * 25, line)
    pdf.save()
    yield "pdf", stream.getvalue()
    stream = io.BytesIO()
    slides = Presentation()
    slide = slides.slides.add_slide(slides.slide_layouts[1])
    slide.shapes.title.text = "Maintenance instructions"
    slide.placeholders[1].text = f"Replace the {FACT} module every thirty days."
    slides.save(stream)
    yield "pptx", stream.getvalue()
    yield "xlsx", sample_workbook()

def sample_workbook(*, missing_formula_result=False):
    from openpyxl import Workbook

    workbook = Workbook()
    workbook.active.append(("Equipment", "Interval in days"))
    workbook.active.append((FACT, 30))
    if missing_formula_result:
        workbook.active["B2"] = "=15+15"
    stream = io.BytesIO()
    workbook.save(stream)
    return stream.getvalue()
