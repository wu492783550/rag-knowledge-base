"""Exercise the packaged PDF precheck in the Document Parser environment."""
from pathlib import Path

import pytest


def test_scan_with_vector_overlay_uses_page_ocr(tmp_path, monkeypatch):
    pymupdf = pytest.importorskip('pymupdf')
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[2] / 'infra/document_parser/sdk'))
    from doc_parser.adapters.pdf_pymupdf_util import inspect_pdf

    path = tmp_path / 'scan.pdf'
    with pymupdf.open() as source, pymupdf.open() as scan:
        page = source.new_page()
        page.insert_text((30, 60), 'Raster text')
        target = scan.new_page()
        target.insert_image(target.rect, stream=page.get_pixmap().tobytes('png'))
        target.draw_line((30, 80), (190, 80))
        scan.save(path)
    assert inspect_pdf(str(path), scan_pdf=True).supports_light_pdf
    assert not inspect_pdf(str(path), scan_pdf=False).supports_light_pdf
