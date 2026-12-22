"""Text carried by structural elements, without rendering or display wrappers."""
from __future__ import annotations


def list_text(items) -> str:
    return "\n".join(part for item in items for part in ((item.marker or "") + item.text, list_text(item.children)) if part)


def element_text(el: object) -> str:
    kind = getattr(el, "type", "")
    if kind == "table":
        table = el.table
        return "\n".join([table.caption or "", *(c.content_text() for c in table.headers),
                          *(c.content_text() for row in table.rows for c in row)]).strip()
    if kind == 'link':
        return ' '.join(part for part in (el.text, el.link.url) if part)
    if kind == "list":
        return list_text(el.list.items)
    if kind == "code":
        return el.code.text
    if kind == "formula":
        return el.formula.latex
    if kind == "image":
        return "\n".join(s for s in (el.image.caption, el.image.ocr_text, el.image.vlm_description) if s)
    if kind == "chart" and el.chart.data:
        return "\n".join([*el.chart.data.headers, *(s for row in el.chart.data.rows for s in row)])
    return str(getattr(el, "text", "") or "")
