from __future__ import annotations

from doc_parser.adapters.base import RawDocument


def apply(raw: RawDocument) -> RawDocument:
    def key(el: object) -> tuple:
        page = getattr(el, "page", None) or 0
        bbox = getattr(el, "bbox", None)
        y = bbox[1] if bbox else 0.0
        x = bbox[0] if bbox else 0.0
        return (page, y, x)

    raw.elements = sorted(raw.elements, key=key)
    return raw
