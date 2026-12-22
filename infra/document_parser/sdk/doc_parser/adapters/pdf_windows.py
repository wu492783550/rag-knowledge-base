from __future__ import annotations

import tempfile
from pathlib import Path

from doc_parser.adapters.base import RawDocument
from doc_parser.infra.storage import temporary_directory


def need_windowing(page_count: int | None, window_size: int = 32) -> bool:
    return bool(page_count and page_count > window_size)


def iter_windows(page_count: int, window_size: int = 32, overlap: int = 1) -> list[tuple[int, int]]:
    """Return 0-based inclusive page ranges [start, end)."""
    if page_count <= 0:
        return []
    if page_count <= window_size:
        return [(0, page_count)]
    step = max(1, window_size - overlap)
    windows: list[tuple[int, int]] = []
    start = 0
    while start < page_count:
        end = min(page_count, start + window_size)
        windows.append((start, end))
        if end >= page_count:
            break
        start += step
    return windows


def extract_pdf_window(src: str, start: int, end: int, dest: str) -> None:
    import fitz

    src_doc = fitz.open(src)
    try:
        out = fitz.open()
        try:
            out.insert_pdf(src_doc, from_page=start, to_page=end - 1)
            out.save(dest)
        finally:
            out.close()
    finally:
        src_doc.close()


def shift_raw(raw: RawDocument, page_offset: int) -> RawDocument:
    """page_offset is 0-based start of window; pages become 1-based absolute."""
    for el in raw.elements:
        if el.page is not None:
            el.page = el.page + page_offset
        if el.page_span is not None:
            a, b = el.page_span
            el.page_span = (a + page_offset, b + page_offset)
    for g in raw.page_geometry:
        g.page = g.page + page_offset
    return raw


def merge_window_raws(
    parts: list[tuple[int, RawDocument | None, str | None]],
    *,
    adapter: str,
    parser_version: str,
) -> RawDocument:
    """parts: (page_offset_0based, raw_or_none, error_code)."""
    elements = []
    geometry = []
    headers = []
    footers = []
    window_errors: list[dict] = []
    extra: dict = {"windows": []}
    seen_h: set[str] = set()
    seen_f: set[str] = set()
    covered_pages: set[int] = set()
    for offset, raw, err in parts:
        extra["windows"].append({"start": offset, "ok": raw is not None, "error": err})
        if err:
            window_errors.append(
                {"code": err, "message": f"window starting at page {offset + 1} failed", "severity": "error"}
            )
            continue
        assert raw is not None
        shifted = shift_raw(raw, offset)
        kept = []
        for el in shifted.elements:
            pages = set(range(el.page_span[0], el.page_span[1] + 1)) if el.page_span else {el.page}
            if el.page is None or not pages.issubset(covered_pages):
                kept.append(el)
                if pages & covered_pages:
                    extra.setdefault('enhancer_warnings', []).append('window_overlap_partial_preserved')
        id_map = {el.id: f"e{len(elements) + i}" for i, el in enumerate(kept, 1)}
        for el in kept:
            el.id = id_map[el.id]
            el.parent_id = id_map.get(el.parent_id)
        elements.extend(kept)
        geometry.extend(g for g in shifted.page_geometry if g.page not in covered_pages)
        covered_pages.update(el.page for el in shifted.elements if el.page is not None)
        covered_pages.update(g.page for g in shifted.page_geometry)
        for h in shifted.headers:
            if h.text not in seen_h:
                seen_h.add(h.text)
                headers.append(h)
        for f in shifted.footers:
            if f.text not in seen_f:
                seen_f.add(f.text)
                footers.append(f)
    from doc_parser.schema.document import DocMetadata

    extra["window_errors"] = window_errors
    return RawDocument(
        adapter=adapter,
        parser_version=parser_version,
        elements=elements,
        page_geometry=sorted(geometry, key=lambda g: g.page),
        headers=headers,
        footers=footers,
        metadata=DocMetadata(headers=headers, footers=footers),
        extra=extra,
    )


def with_temp_window(src: str, start: int, end: int):
    td = tempfile.TemporaryDirectory(prefix="pdfwin_", dir=temporary_directory())
    path = Path(td.name) / f"w_{start}_{end}.pdf"
    extract_pdf_window(src, start, end, str(path))
    return td, str(path)
