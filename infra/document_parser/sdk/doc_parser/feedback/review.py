from __future__ import annotations

from typing import Any

from doc_parser.schema.document import Document, HeadingElement, ImageElement, TableElement, TablePayload


def apply_ops(doc: Document, ops: list[dict[str, Any]]) -> Document:
    by_id = {el.id: el for el in doc.elements}
    drop: set[str] = set()
    changed = False
    for op in ops:
        kind = op.get("op")
        eid = op.get("id")
        el = by_id.get(eid)
        if kind == "drop" and eid:
            drop.add(eid)
            changed |= eid in by_id
            continue
        if el is None:
            continue
        if kind == "set_level" and isinstance(el, HeadingElement):
            el.level = int(op["level"])
            changed = True
        elif kind == "set_parent":
            el.parent_id = op.get("parent_id")
            changed = True
        elif kind == "replace_table" and isinstance(el, TableElement):
            el.table = TablePayload.model_validate(op["table"])
            changed = True
        elif kind == 'confirm_table_header' and isinstance(el, TableElement):
            el.table.header_confirmed = True
            changed = True
        elif kind == 'verify_image_description' and isinstance(el, ImageElement):
            el.image.vlm_verified = True
            changed = True
        elif kind == 'assign_table_image' and isinstance(el, ImageElement):
            from doc_parser.errors import ParserError
            from doc_parser.schema.document import TableCellLocation
            from doc_parser.util.table_images import locate_cell, recognized_image_text
            location = TableCellLocation(table_id=op['table_id'], row=op['row'], col=op['col'], association='reviewed')
            target = by_id.get(location.table_id)
            cell = locate_cell(target.table, location.row, location.col) if isinstance(target, TableElement) else None
            if cell is None:
                raise ParserError('INVALID_REVIEW_OP', 'Target table cell is missing or ambiguous')
            previous = el.image.table_cell
            if previous is not None:
                old = by_id.get(previous.table_id)
                old_cell = locate_cell(old.table, previous.row, previous.col) if isinstance(old, TableElement) else None
                if old_cell is not None:
                    old_cell.image_texts.pop(el.id, None)
            el.image.table_cell = location
            el.parent_id = target.id
            text = recognized_image_text(el.image)
            if text:
                cell.image_texts[el.id] = text
                target.table.markdown = None
            el.image.text_in_elements = bool(text)
            resolved = f'table_image_review:{el.id}:floating_anchor'
            doc.parse_info.warnings = [warning for warning in doc.parse_info.warnings if warning != resolved]
            changed = True
        elif kind == "set_caption" and isinstance(el, ImageElement):
            el.image.caption = op.get("caption")
            changed = True
        elif kind == "set_link" and getattr(el, "spans", None) is not None:
            from doc_parser.schema.document import Link, TextSpan
            from doc_parser.util.links import classify_url

            start, end, url = int(op["start"]), int(op["end"]), op["url"]
            text = getattr(el, "text", "")[start:end]
            el.spans.append(
                TextSpan(text=text, start=start, end=end, link=Link(url=url, kind=classify_url(url), start=0, end=len(text)))
            )
            changed = True
    if drop:
        doc.elements = [el for el in doc.elements if el.id not in drop]
    if changed:
        doc.parse_info.quality_status = 'unassessed'
        doc.parse_info.quality_score = None
        doc.parse_info.quality_issues = []
    return doc
