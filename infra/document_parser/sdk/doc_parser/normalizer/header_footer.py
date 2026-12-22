from __future__ import annotations

from collections import Counter

from doc_parser.adapters.base import RawDocument
from doc_parser.schema.document import HeaderFooter, HeadingElement, ParagraphElement


def apply(raw: RawDocument) -> RawDocument:
    by_page: dict[int, list] = {}
    for el in raw.elements:
        if el.page is None or el.bbox is None:
            continue
        by_page.setdefault(el.page, []).append(el)
    if len(by_page) < 2:
        _merge_meta(raw)
        return raw
    geom = {g.page: g for g in raw.page_geometry}
    header_texts: list[str] = []
    footer_texts: list[str] = []
    drop_ids: set[str] = set()
    for page, els in by_page.items():
        g = geom.get(page)
        height = g.height_pt if g else None
        if not height:
            continue
        for el in els:
            if not isinstance(el, (ParagraphElement, HeadingElement)):
                continue
            text = getattr(el, "text", "") or ""
            if not text or len(text) > 80:
                continue
            y0, y1 = el.bbox[1], el.bbox[3]
            if y1 < height * 0.08:
                header_texts.append(text)
                drop_ids.add(el.id)
            elif y0 > height * 0.92:
                footer_texts.append(text)
                drop_ids.add(el.id)
    keep_h = {t for t, c in Counter(header_texts).items() if c >= max(2, len(by_page) // 3)}
    keep_f = {t for t, c in Counter(footer_texts).items() if c >= max(2, len(by_page) // 3)}
    raw.elements = [
        el
        for el in raw.elements
        if not (
            el.id in drop_ids
            and isinstance(el, (ParagraphElement, HeadingElement))
            and (getattr(el, "text", "") in keep_h or getattr(el, "text", "") in keep_f)
        )
    ]
    for t in keep_h:
        if not any(h.text == t for h in raw.headers):
            raw.headers.append(HeaderFooter(text=t, pages="all", bbox_hint="top"))
    for t in keep_f:
        if not any(h.text == t for h in raw.footers):
            raw.footers.append(HeaderFooter(text=t, pages="all", bbox_hint="bottom"))
    _merge_meta(raw)
    return raw


def _merge_meta(raw: RawDocument) -> None:
    raw.metadata.headers = raw.headers
    raw.metadata.footers = raw.footers
