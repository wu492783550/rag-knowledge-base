from __future__ import annotations

from doc_parser.adapters.base import RawDocument
from doc_parser.schema.document import ParagraphElement


def apply(raw: RawDocument) -> RawDocument:
    seen: set[str] = set()
    out = []
    for el in raw.elements:
        if isinstance(el, ParagraphElement):
            key = el.text.strip()
            if len(key) >= 40 and key in seen:
                continue
            if len(key) >= 40:
                seen.add(key)
        out.append(el)
    raw.elements = out
    return raw
