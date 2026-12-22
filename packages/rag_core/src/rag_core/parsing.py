"""Small parsing adapters for P0 fixtures, reusable by the future ingestion worker.

These adapters do not replace the worker's process/resource isolation.
"""
import hashlib
import re
import zipfile
from dataclasses import dataclass
from pathlib import Path

from docx import Document
from docx.table import Table
from pypdf import PdfReader
from pypdf.errors import PdfReadError


@dataclass(frozen=True)
class DocumentBlock:
    block_id: str
    source: str
    location: str
    heading_path: tuple[str, ...]
    text: str


class ParseError(ValueError):
    def __init__(self, code: str):
        self.code = code
        super().__init__(code)


def _markdown(text: str):
    headings: list[str] = []
    paragraph: list[str] = []
    start = 1
    fenced = False
    for number, line in enumerate(text.splitlines() + [""], 1):
        heading = re.match(r"^(#{1,6})\s+(.+)$", line) if not fenced else None
        if (heading or not line.strip()) and paragraph:
            yield f"line:{start}", tuple(headings), "\n".join(paragraph).strip()
            paragraph = []
        if heading:
            level = len(heading[1])
            headings = headings[:level - 1] + [heading[2].strip()]
        elif line.strip():
            if not paragraph:
                start = number
            paragraph.append(line)
        if line.lstrip().startswith(("```", "~~~")):
            fenced = not fenced


def _docx(path: Path):
    with zipfile.ZipFile(path) as archive:
        if sum(info.file_size for info in archive.infolist()) > 50 * 1024 * 1024:
            raise ParseError("expanded_document_too_large")
    headings: list[str] = []
    for index, element in enumerate(Document(path).iter_inner_content(), 1):
        if isinstance(element, Table):
            text = "\n".join(" | ".join(cell.text for cell in row.cells) for row in element.rows)
        else:
            text = element.text
            style = element.style.name if element.style else ""
            match = re.fullmatch(r"Heading ([1-6])", style)
            if match:
                level = int(match[1])
                headings = headings[:level - 1] + [text]
                continue
        if text.strip():
            yield f"element:{index}", tuple(headings), text.strip()


def _pdf(path: Path):
    reader = PdfReader(path)
    if reader.is_encrypted:
        raise ParseError("encrypted_document")
    if len(reader.pages) > 500:
        raise ParseError("too_many_pages")
    texts = [(page.extract_text() or "").strip() for page in reader.pages]
    if not any(texts):
        raise ParseError("no_extractable_text")
    if not all(texts):
        # Mixed scan/text files need review; never silently lose a page.
        raise ParseError("page_without_text")
    for index, text in enumerate(texts, 1):
        yield f"page:{index}", (), text


def parse_document(path: Path) -> list[DocumentBlock]:
    path = Path(path)
    suffix = path.suffix.lower()
    if suffix not in {".md", ".txt", ".docx", ".pdf"}:
        raise ParseError("unsupported_format")
    if path.stat().st_size > 50 * 1024 * 1024:
        raise ParseError("document_too_large")
    digest = hashlib.sha256(path.read_bytes()).hexdigest()
    try:
        if suffix in {".md", ".txt"}:
            text = path.read_text(encoding="utf-8-sig")
            raw = _markdown(text) if suffix == ".md" else [("line:1", (), text.strip())]
        elif suffix == ".docx":
            raw = _docx(path)
        else:
            raw = _pdf(path)
        blocks = [
            DocumentBlock(
                block_id=hashlib.sha256(f"{digest}:{location}".encode()).hexdigest()[:24],
                source=path.name,
                location=location,
                heading_path=headings,
                text=text,
            )
            for location, headings, text in raw if text
        ]
    except (UnicodeError, zipfile.BadZipFile, PdfReadError, KeyError) as exc:
        raise ParseError("invalid_document") from exc
    if not blocks:
        raise ParseError("no_extractable_text")
    return blocks
