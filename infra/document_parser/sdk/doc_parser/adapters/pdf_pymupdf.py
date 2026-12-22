"""Last-resort born-digital PDF adapter. Used only when MinerU/Docling are unavailable or exhausted."""

from __future__ import annotations

from typing import Any

from doc_parser.adapters.base import ParseOptions, PrecheckResult, RawDocument
from doc_parser.errors import EngineMissing
from doc_parser.schema.document import (
    DocMetadata,
    HeadingElement,
    ImageElement,
    ImagePayload,
    Link,
    ParagraphElement,
    SourceRef,
    TableCell,
    TableElement,
    TablePayload,
    TextSpan,
)
from doc_parser.util.html_table import cells_to_markdown
from doc_parser.util.ids import IdSeq
from doc_parser.util.links import classify_url
from doc_parser.util.text import clean_text


class PdfPymupdfAdapter:
    format = "pdf"
    name = "pdf_pymupdf"
    _file_type = "pdf"

    def can_handle(self, path: str, precheck: PrecheckResult) -> bool:
        return False

    def quality_hint(self) -> dict[str, Any]:
        return {"implemented": True, "role": "emergency_fallback", "format": "pdf"}

    def parse(self, path: str, options: ParseOptions) -> RawDocument:
        try:
            import fitz
        except ImportError as exc:
            raise EngineMissing("pymupdf") from exc

        from doc_parser.adapters.pdf_pymupdf_util import header_footer_candidates, page_geometry
        from doc_parser.adapters.pdf_geometry import unrotate_box

        doc = fitz.open(path)
        try:
            if doc.is_encrypted and not doc.is_unlocked:
                from doc_parser.errors import ParserError

                raise ParserError("ENCRYPTED", "PDF is encrypted")
            ids = IdSeq()
            elements: list = []
            path_stack: list[str] = []
            parent_id: str | None = None
            adapter = self.name
            sizes: list[float] = []
            for page in doc:
                for b in page.get_text("dict").get("blocks", []):
                    for line in b.get("lines", []):
                        for sp in line.get("spans", []):
                            sizes.append(float(sp.get("size") or 0))
            heading_cut = _heading_cutoff(sizes)
            for pi, page in enumerate(doc):
                page_no = pi + 1
                links = []
                for lk in page.get_links() or []:
                    uri = lk.get("uri") or ""
                    if not uri and lk.get("page") is not None:
                        uri = f"#page={int(lk['page']) + 1}"
                    rect = lk.get("from")
                    if rect is not None and uri:
                        links.append((fitz.Rect(unrotate_box(page, rect)), uri))
                try:
                    tabs = page.find_tables()
                    for t in tabs.tables if tabs else []:
                        data = t.extract()
                        if not data:
                            continue
                        headers = [TableCell(text=clean_text(c or ""), row=0, col=i) for i, c in enumerate(data[0])]
                        rows = [
                            [TableCell(text=clean_text(c or ""), row=r, col=i) for i, c in enumerate(row)]
                            for r, row in enumerate(data[1:])
                        ]
                        payload = TablePayload(headers=headers, rows=rows, inferred_header=True)
                        payload.markdown = cells_to_markdown(payload)
                        elements.append(
                            TableElement(
                                id=ids.next(),
                                table=payload,
                                page=page_no,
                                parent_id=parent_id,
                                path=list(path_stack),
                                source_ref=SourceRef(adapter=adapter, block_id=f"p{page_no}-table"),
                            )
                        )
                except Exception:
                    pass
                blocks = page.get_text("dict").get("blocks", [])
                for bi, b in enumerate(blocks):
                    if b.get("type") == 1:
                        elements.append(
                            ImageElement(
                                id=ids.next(),
                                image=ImagePayload(),
                                page=page_no,
                                bbox=_bbox(b.get("bbox")),
                                parent_id=parent_id,
                                path=list(path_stack),
                                source_ref=SourceRef(adapter=adapter, block_id=f"p{page_no}-img{bi}"),
                            )
                        )
                        continue
                    lines_out = []
                    max_size = 0.0
                    for line in b.get("lines", []):
                        text = "".join(sp.get("text") or "" for sp in line.get("spans", []))
                        max_size = max(max_size, max((float(sp.get("size") or 0) for sp in line.get("spans", [])), default=0))
                        lines_out.append(text)
                    text = clean_text("\n".join(lines_out))
                    if not text:
                        continue
                    bbox = _bbox(b.get("bbox"))
                    spans = _attach_links(text, bbox, links)
                    ref = SourceRef(adapter=adapter, block_id=f"p{page_no}-b{bi}")
                    if heading_cut and max_size >= heading_cut and len(text) < 80:
                        eid = ids.next()
                        path_stack = [text]
                        parent_id = eid
                        elements.append(
                            HeadingElement(
                                id=eid,
                                text=text,
                                level=1,
                                page=page_no,
                                bbox=bbox,
                                path=list(path_stack),
                                spans=spans,
                                source_ref=ref,
                            )
                        )
                    else:
                        elements.append(
                            ParagraphElement(
                                id=ids.next(),
                                text=text,
                                page=page_no,
                                bbox=bbox,
                                parent_id=parent_id,
                                path=list(path_stack),
                                spans=spans,
                                source_ref=ref,
                            )
                        )
            hs, fs = header_footer_candidates(path)
            geom = page_geometry(path)
            return RawDocument(
                adapter=self.name,
                parser_version=getattr(fitz, "__version__", "pymupdf"),
                elements=elements,
                page_geometry=geom,
                headers=hs,
                footers=fs,
                metadata=DocMetadata(
                    title=PathName(path),
                    page_count=doc.page_count,
                    headers=hs,
                    footers=fs,
                ),
            )
        finally:
            doc.close()


def PathName(path: str) -> str:
    from pathlib import Path

    return Path(path).stem


def _bbox(bbox: list[float] | None) -> list[float] | None:
    if not bbox:
        return None
    return [float(x) for x in bbox]


def _heading_cutoff(sizes: list[float]) -> float | None:
    if not sizes:
        return None
    sizes = sorted(sizes)
    median = sizes[len(sizes) // 2]
    return median * 1.35


def _attach_links(text: str, bbox: list[float] | None, links: list) -> list[TextSpan]:
    if not bbox:
        return []
    spans: list[TextSpan] = []
    for rect, uri in links:
        rx0, ry0, rx1, ry1 = float(rect.x0), float(rect.y0), float(rect.x1), float(rect.y1)
        ix0, iy0, ix1, iy1 = bbox
        overlap_x = max(0, min(ix1, rx1) - max(ix0, rx0))
        overlap_y = max(0, min(iy1, ry1) - max(iy0, ry0))
        if overlap_x > 2 and overlap_y > 2 and not any(s.link.url == uri for s in spans):
            spans.append(
                TextSpan(
                    text=text,
                    start=0,
                    end=len(text),
                    link=Link(url=uri, kind=classify_url(uri), start=0, end=len(text)),
                )
            )
    return spans
