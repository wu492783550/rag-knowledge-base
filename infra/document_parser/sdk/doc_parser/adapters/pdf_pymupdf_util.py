"""PyMuPDF infrastructure: precheck geometry/text layer and native annots. Not a main AST producer by default."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from doc_parser.schema.document import HeaderFooter, Link, PageGeometry
from doc_parser.util.links import classify_url
from doc_parser.adapters.pdf_geometry import page_size, unrotate_box


def pymupdf_available() -> bool:
    try:
        import fitz  # noqa: F401

        return True
    except ImportError:
        return False


@dataclass
class PdfInspect:
    encrypted: bool = False
    page_count: int = 0
    has_text_layer: bool = False
    supports_light_pdf: bool = False
    chars_per_page: float = 0.0
    scan_quality: str = "high"
    layout_complexity: str = "simple"
    complexity_score: int = 0
    page_geometry: list[PageGeometry] = field(default_factory=list)
    language_hint: str | None = None
    warnings: list[str] = field(default_factory=list)


def inspect_pdf(path: str, max_pages: int = 1000, *, scan_pdf: bool = False) -> PdfInspect:
    import fitz

    result = PdfInspect()
    doc = fitz.open(path)
    try:
        result.encrypted = bool(doc.is_encrypted)
        if result.encrypted and not doc.is_unlocked:
            result.warnings.append("encrypted")
            result.page_count = doc.page_count
            return result
        result.page_count = doc.page_count
        if result.page_count > max_pages:
            result.warnings.append("too_many_pages")
        pages = _sample_indices(result.page_count)
        chars: list[int] = []
        tableish = 0
        narrow = 0
        image_heavy = 0
        dpi_low = 0
        sampled_text = []
        plain_pages = result.page_count == len(pages) and 0 < result.page_count <= 20
        sparse = False
        for i in pages:
            page = doc[i]
            rect = fitz.Rect(0, 0, *page_size(page))
            result.page_geometry.append(
                PageGeometry(page=i + 1, width_pt=float(rect.width), height_pt=float(rect.height), rotation=int(page.rotation))
            )
            text = page.get_text("text") or ""
            sampled_text.append(text)
            chars.append(len(text.strip()))
            blocks = page.get_text("dict").get("blocks", [])
            widths = []
            img_area = 0.0
            page_area = max(rect.width * rect.height, 1)
            drawings = page.get_drawings()
            if plain_pages:
                sparse |= not text.strip()
                lines = [line for block in blocks if block.get('type') == 0
                         for line in block.get('lines', [])]
                if text.strip():
                    starts = [line['bbox'][0] for line in lines]
                    plain_pages = (not drawings and not any(block.get('type') == 1 for block in blocks) and bool(starts)
                                   and max(starts) - min(starts) < 12
                                   and all(line['dir'] == (1, 0) for line in lines))
                else:
                    plain_pages = not drawings and sum(block.get('type') == 1 for block in blocks) <= 1
            h_lines = sum(1 for d in drawings if _looks_hline(d))
            if h_lines >= 6:
                tableish += 1
            for b in blocks:
                if b.get("type") == 1:
                    bbox = b.get("bbox") or [0, 0, 0, 0]
                    img_area += max(0.0, (bbox[2] - bbox[0]) * (bbox[3] - bbox[1]))
                    continue
                for line in b.get("lines", []):
                    bb = line.get("bbox") or [0, 0, 0, 0]
                    widths.append(bb[2] - bb[0])
            if widths:
                widths.sort()
                median = widths[len(widths) // 2]
                if median < 0.45 * rect.width:
                    narrow += 1
            if img_area / page_area > 0.25:
                image_heavy += 1
            images = page.get_images()
            for img in images[:3]:
                xref = img[0]
                try:
                    meta = doc.extract_image(xref)
                    w, h = meta.get("width") or 0, meta.get("height") or 0
                    if w and h and min(w, h) < 150:
                        dpi_low += 1
                except Exception:
                    pass
        n = max(len(pages), 1)
        result.chars_per_page = sum(chars) / n
        result.has_text_layer = result.chars_per_page >= 40
        result.supports_light_pdf = plain_pages and sparse and any(chars)
        if scan_pdf and 0 < result.page_count <= max_pages and not any(chars):
            result.supports_light_pdf = all(
                not page.get_text().strip() and page.get_image_info()
                for page in doc
            )
        score = 0
        if (not result.has_text_layer) or result.chars_per_page < 40:
            score += 2
        if tableish / n > 0.15:
            score += 2
        if narrow / n >= 0.5:
            score += 1
        if result.page_count > 80 and _high_variance(chars):
            score += 1
        if dpi_low:
            score += 1
            result.scan_quality = "medium"
        if image_heavy / n > 0.5:
            score += 1
        if not result.has_text_layer:
            result.scan_quality = "low"
        result.complexity_score = score
        result.layout_complexity = "complex" if score >= 4 else "medium" if score >= 2 else "simple"
        blob = "".join(sampled_text)[:4000]
        result.language_hint = _lang_hint(blob)
        return result
    finally:
        doc.close()


def extract_links(path: str) -> list[tuple[int, tuple[float, float, float, float], str]]:
    """Return (page_1based, bbox_top_left, uri)."""
    import fitz

    out: list[tuple[int, tuple[float, float, float, float], str]] = []
    doc = fitz.open(path)
    try:
        if doc.is_encrypted and not doc.is_unlocked:
            return out
        for i, page in enumerate(doc):
            for link in page.get_links() or []:
                uri = link.get("uri") or ""
                if not uri and link.get("page") is not None:
                    uri = f"#page={int(link['page']) + 1}"
                rect = link.get("from")
                if rect is None:
                    continue
                # Text extraction uses unrotated, top-left page coordinates.
                bbox = tuple(unrotate_box(page, rect))
                out.append((i + 1, bbox, uri))
        return out
    finally:
        doc.close()


def header_footer_candidates(path: str) -> tuple[list[HeaderFooter], list[HeaderFooter]]:
    import fitz

    headers: dict[str, int] = {}
    footers: dict[str, int] = {}
    doc = fitz.open(path)
    try:
        if doc.is_encrypted and not doc.is_unlocked:
            return [], []
        n = min(doc.page_count, 12)
        for i in range(n):
            page = doc[i]
            h = page_size(page)[1]
            blocks = page.get_text("blocks")
            for b in blocks:
                x0, y0, x1, y1, text, *_ = b
                text = (text or "").strip()
                if len(text) < 2:
                    continue
                if y1 < h * 0.08:
                    headers[text] = headers.get(text, 0) + 1
                elif y0 > h * 0.92:
                    footers[text] = footers.get(text, 0) + 1
        need = max(2, n // 3)
        hs = [HeaderFooter(text=t, pages="all", bbox_hint="top") for t, c in headers.items() if c >= need]
        fs = [HeaderFooter(text=t, pages="all", bbox_hint="bottom") for t, c in footers.items() if c >= need]
        return hs, fs
    finally:
        doc.close()


def page_geometry(path: str) -> list[PageGeometry]:
    import fitz

    doc = fitz.open(path)
    try:
        out = []
        for i, page in enumerate(doc):
            width, height = page_size(page)
            out.append(PageGeometry(page=i + 1, width_pt=width, height_pt=height, rotation=int(page.rotation)))
        return out
    finally:
        doc.close()


def _sample_indices(page_count: int) -> list[int]:
    if page_count <= 20:
        return list(range(page_count))
    idxs = {0, page_count - 1}
    for k in range(8):
        idxs.add(round(k * (page_count - 1) / 7))
    return sorted(idxs)


def _looks_hline(drawing: dict[str, Any]) -> bool:
    items = drawing.get("items") or []
    for item in items:
        if not item or item[0] not in {"l", "re"}:
            continue
        if item[0] == "l" and len(item) >= 3:
            p1, p2 = item[1], item[2]
            if abs(p1.y - p2.y) < 1.5 and abs(p1.x - p2.x) > 40:
                return True
    return False


def _high_variance(chars: list[int]) -> bool:
    if len(chars) < 3:
        return False
    mean = sum(chars) / len(chars)
    var = sum((c - mean) ** 2 for c in chars) / len(chars)
    return var > (mean * mean) if mean else False


def _lang_hint(text: str) -> str | None:
    if not text.strip():
        return None
    cjk = sum(1 for ch in text if "\u4e00" <= ch <= "\u9fff")
    latin = sum(1 for ch in text if "A" <= ch <= "z")
    if cjk and latin:
        return "mixed"
    if cjk:
        return "zh"
    if latin:
        return "en"
    return None


def link_from_uri(uri: str) -> Link:
    return Link(url=uri, kind=classify_url(uri))
