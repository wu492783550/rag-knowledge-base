from __future__ import annotations

from doc_parser.adapters.base import RawDocument
from doc_parser.util.text import clean_text


def apply(raw: RawDocument) -> RawDocument:
    for el in raw.elements:
        if hasattr(el, "text"):
            el.text = clean_text(getattr(el, "text"))  # type: ignore[attr-defined]
        if getattr(el, "table", None):
            for c in el.table.headers:  # type: ignore[union-attr]
                c.text = clean_text(c.text)
            for row in el.table.rows:  # type: ignore[union-attr]
                for c in row:
                    c.text = clean_text(c.text)
    return raw
