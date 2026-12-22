from pathlib import Path

import pytest
from pypdf import PdfWriter

from rag_core.parsing import ParseError, parse_document

FIXTURES = Path(__file__).resolve().parents[2] / "evals/fixtures"


def test_markdown_preserves_fact_and_heading_location():
    blocks = parse_document(FIXTURES / "travel.md")
    assert len(blocks) == 2
    assert blocks[0].heading_path == ("差旅制度", "报销期限")
    assert "30天" in blocks[0].text
    assert blocks[0].location == "line:5"
    assert blocks[0].source == "travel.md"
    assert blocks[0].block_id == parse_document(FIXTURES / "travel.md")[0].block_id


def test_docx_keeps_table_headers_units_and_document_order():
    blocks = parse_document(FIXTURES / "device.docx")
    assert len(blocks) == 2
    assert "USB-C" in blocks[0].text
    assert "型号" in blocks[1].text and "保修期" in blocks[1].text
    assert "ZX-42" in blocks[1].text and "24个月" in blocks[1].text
    assert blocks[1].location == "element:3"
    assert blocks[1].heading_path == ("设备说明",)


def test_pdf_preserves_chinese_and_page_number():
    blocks = parse_document(FIXTURES / "network.pdf")
    assert len(blocks) == 2
    assert "VPN" in blocks[0].text and "员工账号" in blocks[0].text
    assert "E101" in blocks[1].text and "证书" in blocks[1].text
    assert [block.location for block in blocks] == ["page:1", "page:2"]


def test_blank_pdf_is_not_successful_ingestion(tmp_path):
    path = tmp_path / "blank.pdf"
    writer = PdfWriter()
    writer.add_blank_page(width=100, height=100)
    writer.write(path)
    with pytest.raises(ParseError) as exc:
        parse_document(path)
    assert exc.value.code == "no_extractable_text"


def test_unsupported_file_is_rejected(tmp_path):
    path = tmp_path / "program.exe"
    path.write_bytes(b"not a document")
    with pytest.raises(ParseError) as exc:
        parse_document(path)
    assert exc.value.code == "unsupported_format"


def test_invalid_encoding_has_a_stable_error(tmp_path):
    path = tmp_path / "broken.txt"
    path.write_bytes(b"\xff\xfe\x00")
    with pytest.raises(ParseError) as exc:
        parse_document(path)
    assert exc.value.code == "invalid_document"
