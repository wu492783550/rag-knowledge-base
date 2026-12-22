from __future__ import annotations

from doc_parser.adapters.base import RawDocument
from doc_parser.schema.document import ParagraphElement


def apply(raw: RawDocument) -> RawDocument:
    out = []
    i = 0
    els = raw.elements
    while i < len(els):
        el = els[i]
        if (
            isinstance(el, ParagraphElement)
            and i + 1 < len(els)
            and isinstance(els[i + 1], ParagraphElement)
            and el.page is not None
            and els[i + 1].page == el.page + 1
            and _should_merge(el.text, els[i + 1].text)
        ):
            nxt = els[i + 1]
            el.text = el.text.rstrip() + nxt.text
            el.page_span = (el.page, nxt.page or el.page)
            i += 2
            out.append(el)
            continue
        out.append(el)
        i += 1
    raw.elements = out
    return raw


def _should_merge(a: str, b: str) -> bool:
    if not a or not b:
        return False
    if a.endswith(("。", "！", "？", ".", "!", "?")):
        return False
    if b[:1].isupper() and a.endswith((".", "!", "?")):
        return False
    return True
