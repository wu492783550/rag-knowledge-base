from __future__ import annotations

from typing import Any

from doc_parser.schema.document import (
    AsideElement,
    CodeElement,
    CodePayload,
    DocMetadata,
    FormulaElement,
    FormulaPayload,
    HeaderFooter,
    HeadingElement,
    ImageElement,
    ImagePayload,
    ListElement,
    ListItem,
    ListPayload,
    PageGeometry,
    ParagraphElement,
    SourceRef,
    TableElement,
    TextSpan,
)
from doc_parser.util.html_table import cells_to_markdown, html_table_to_payload
from doc_parser.util.ids import IdSeq
from doc_parser.util.links import classify_url
from doc_parser.schema.document import Link
from doc_parser.util.text import clean_text
from doc_parser.adapters.base import RawDocument


def map_mineru_payload(payload: dict[str, Any] | list[Any], parser_version: str = "mineru") -> RawDocument:
    if isinstance(payload, list):
        return map_content_list(payload, parser_version)
    schema = payload.get("schema") or ""
    if schema == "docvortex.middle" or "pages" in payload and "blocks" in (payload.get("pages") or [{}])[0]:
        return map_middle_json(payload, parser_version)
    if isinstance(payload.get("pdf_info"), list):
        return map_legacy_middle(payload, parser_version)
    content = payload.get("content_list") or payload.get("pdf_info")
    if isinstance(content, list):
        return map_content_list(content, parser_version)
    raise ValueError("unrecognized MinerU payload")


def _page_geom_from_ext(payload: dict[str, Any]) -> list[PageGeometry]:
    ext = (payload.get("extensions") or {}).get("docvortex_layout") or {}
    pages = ext.get("pages") or []
    out: list[PageGeometry] = []
    for p in pages:
        idx = int(p.get("page_idx", 0)) + 1
        out.append(
            PageGeometry(
                page=idx,
                width_pt=float(p.get("width_pt") or 595.28),
                height_pt=float(p.get("height_pt") or 841.89),
                rotation=int(p.get("rotation") or 0),
            )
        )
    return out


def _geom_map(geom: list[PageGeometry]) -> dict[int, PageGeometry]:
    return {g.page: g for g in geom}


def convert_bbox(bbox: list[float] | None, page: int, geom: dict[int, PageGeometry], mode: str) -> list[float] | None:
    if not bbox or len(bbox) != 4:
        return None
    g = geom.get(page)
    if g is None:
        return [float(x) for x in bbox]
    x0, y0, x1, y1 = (float(x) for x in bbox)
    mx = max(abs(x0), abs(y0), abs(x1), abs(y1))
    if mode == "norm1000" or mx > 1.5 and mx <= 1000.5:
        x0, x1 = x0 / 1000 * g.width_pt, x1 / 1000 * g.width_pt
        y0, y1 = y0 / 1000 * g.height_pt, y1 / 1000 * g.height_pt
    elif mode == "norm1" or mx <= 1.5:
        x0, x1 = x0 * g.width_pt, x1 * g.width_pt
        y0, y1 = y0 * g.height_pt, y1 * g.height_pt
    if x0 > x1:
        x0, x1 = x1, x0
    if y0 > y1:
        y0, y1 = y1, y0
    return [x0, y0, x1, y1]


def map_content_list(items: list[dict[str, Any]], parser_version: str, geom: list[PageGeometry] | None = None) -> RawDocument:
    ids = IdSeq()
    elements: list = []
    headers: list[HeaderFooter] = []
    footers: list[HeaderFooter] = []
    gmap = _geom_map(geom or [])
    path_stack: list[str] = []
    parent_id: str | None = None
    adapter = "pdf_mineru"
    for i, item in enumerate(items):
        typ = item.get("type") or "text"
        page = int(item.get("page_idx", 0)) + 1
        bbox = convert_bbox(item.get("bbox"), page, gmap, "norm1000")
        ref = SourceRef(adapter=adapter, block_id=str(i), mineru_index=i)
        if typ in {"header", "page_header"}:
            headers.append(HeaderFooter(text=clean_text(item.get("text") or ""), pages="all", bbox_hint="top"))
            continue
        if typ in {"footer", "page_footer", "page_number"}:
            footers.append(HeaderFooter(text=clean_text(item.get("text") or ""), pages="all", bbox_hint="bottom"))
            continue
        if typ in {"title", "doc_title", "paragraph_title"} or item.get("text_level"):
            text = clean_text(item.get("text") or "")
            level = int(item.get("text_level") or item.get("level") or (1 if typ == "doc_title" else 2))
            level = max(1, min(level, 6))
            eid = ids.next()
            path_stack = path_stack[: level - 1] + [text]
            parent_id = eid
            elements.append(
                HeadingElement(id=eid, text=text, level=level, page=page, bbox=bbox, path=list(path_stack), source_ref=ref)
            )
            continue
        if typ == "table":
            html = item.get("table_body") or item.get("html") or ""
            caption = None
            cap = item.get("table_caption") or item.get("caption")
            if isinstance(cap, list):
                caption = clean_text(" ".join(str(x) for x in cap))
            elif cap:
                caption = clean_text(str(cap))
            payload = html_table_to_payload(html, caption)
            payload.markdown = cells_to_markdown(payload)
            elements.append(
                TableElement(id=ids.next(), table=payload, page=page, bbox=bbox, parent_id=parent_id, path=list(path_stack), source_ref=ref)
            )
            continue
        if typ in {"image", "figure"}:
            cap = item.get("image_caption") or item.get("caption")
            if isinstance(cap, list):
                cap = " ".join(str(x) for x in cap)
            elements.append(
                ImageElement(
                    id=ids.next(),
                    image=ImagePayload(ref=item.get("img_path") or item.get("image_path"), caption=clean_text(str(cap or "")) or None),
                    page=page,
                    bbox=bbox,
                    parent_id=parent_id,
                    path=list(path_stack),
                    source_ref=ref,
                )
            )
            continue
        if typ in {"equation", "formula"}:
            latex = item.get("text") or item.get("latex") or ""
            elements.append(
                FormulaElement(
                    id=ids.next(),
                    formula=FormulaPayload(latex=latex),
                    page=page,
                    bbox=bbox,
                    parent_id=parent_id,
                    path=list(path_stack),
                    source_ref=ref,
                )
            )
            continue
        if typ == "code":
            elements.append(
                CodeElement(
                    id=ids.next(),
                    code=CodePayload(text=item.get("text") or "", language=item.get("guess_lang")),
                    page=page,
                    bbox=bbox,
                    parent_id=parent_id,
                    path=list(path_stack),
                    source_ref=ref,
                )
            )
            continue
        if typ in {"list", "index"}:
            items_l = item.get("list_items") or [item.get("text") or ""]
            payload = ListPayload(items=[ListItem(text=clean_text(str(x))) for x in items_l if str(x).strip()])
            elements.append(
                ListElement(id=ids.next(), list=payload, page=page, bbox=bbox, parent_id=parent_id, path=list(path_stack), source_ref=ref)
            )
            continue
        if typ in {"aside_text", "aside"}:
            elements.append(
                AsideElement(
                    id=ids.next(),
                    text=clean_text(item.get("text") or ""),
                    page=page,
                    bbox=bbox,
                    parent_id=parent_id,
                    path=list(path_stack),
                    source_ref=ref,
                )
            )
            continue
        text = clean_text(item.get("text") or "")
        if text:
            elements.append(
                ParagraphElement(
                    id=ids.next(),
                    text=text,
                    page=page,
                    bbox=bbox,
                    parent_id=parent_id,
                    path=list(path_stack),
                    source_ref=ref,
                )
            )
    producer = parser_version
    return RawDocument(
        adapter="pdf_mineru",
        parser_version=producer,
        elements=elements,
        page_geometry=geom or [],
        headers=_dedupe_hf(headers),
        footers=_dedupe_hf(footers),
        metadata=DocMetadata(headers=_dedupe_hf(headers), footers=_dedupe_hf(footers)),
    )


def _inline_text(content: Any) -> tuple[str, list[TextSpan]]:
    if isinstance(content, str):
        t = content
        return t, [TextSpan(text=t, start=0, end=len(t))] if t else []
    if not isinstance(content, list):
        return "", []
    parts: list[str] = []
    spans: list[TextSpan] = []
    for node in content:
        if not isinstance(node, dict):
            continue
        ntype = node.get("type")
        if ntype == "hyperlink":
            inner, _ = _inline_text(node.get("content") or [])
            url = node.get("url") or ""
            start = len("".join(parts))
            parts.append(inner)
            spans.append(
                TextSpan(
                    text=inner,
                    start=start,
                    end=start + len(inner),
                    link=Link(url=url, kind=classify_url(url), start=0, end=len(inner)),
                )
            )
        else:
            text = node.get("content") or node.get("text") or ""
            if isinstance(text, list):
                text, _ = _inline_text(text)
            start = len("".join(parts))
            parts.append(str(text))
            kind = "formula" if ntype in {"equation_inline", "equation"} else "code" if ntype == "code_inline" else "text"
            spans.append(TextSpan(text=str(text), start=start, end=start + len(str(text)), kind=kind))
    return "".join(parts), spans


def _middle_children(block: dict) -> list[dict]:
    content = block.get('blocks') or block.get('content') or []
    return [child for child in content if isinstance(child, dict)] if isinstance(content, list) else []


def _middle_list_items(children: list[dict]) -> list[ListItem]:
    items = []
    for child in children:
        if child.get('type') in {'list', 'index'}:
            nested = _middle_list_items(_middle_children(child))
            if items:
                items[-1].children.extend(nested)
            else:
                items.extend(nested)
        else:
            text, spans = _inline_text(child.get('content'))
            if text.strip():
                items.append(ListItem(text=text, spans=spans))
    return items


def map_middle_json(payload: dict[str, Any], parser_version: str) -> RawDocument:
    geom = _page_geom_from_ext(payload)
    gmap = _geom_map(geom)
    ids = IdSeq()
    elements: list = []
    headers: list[HeaderFooter] = []
    footers: list[HeaderFooter] = []
    path_stack: list[str] = []
    parent_id: str | None = None
    adapter = "pdf_mineru"
    meta = payload.get("metadata") or {}
    producer = ((meta.get("producer") or {}).get("version")) or parser_version
    tier = ((payload.get("extensions") or {}).get("mineru") or {}).get("tier")
    parse_mode = ((payload.get("extensions") or {}).get("mineru") or {}).get("parse_mode")
    for page in payload.get("pages") or []:
        page_no = int(page.get("page_idx", 0)) + 1
        for block in page.get("blocks") or []:
            typ = block.get("type") or "text"
            bbox = convert_bbox(block.get("bbox"), page_no, gmap, "norm1")
            idx = block.get("index")
            ref = SourceRef(adapter=adapter, block_id=str(idx), mineru_index=idx, parse_mode=parse_mode)
            text, spans = _inline_text(block.get("content"))
            text = text if typ == 'code' else clean_text(text)
            if typ in {"header", "page_header"}:
                headers.append(HeaderFooter(text=text, pages="all", bbox_hint="top"))
                continue
            if typ in {"footer", "page_footer", "page_number"}:
                footers.append(HeaderFooter(text=text, pages="all", bbox_hint="bottom"))
                continue
            if typ in {"doc_title", "paragraph_title"}:
                level = 1 if typ == "doc_title" else int(block.get("level") or 2)
                level = max(1, min(level, 6))
                eid = ids.next()
                path_stack = path_stack[: level - 1] + [text]
                parent_id = eid
                elements.append(
                    HeadingElement(
                        id=eid, text=text, level=level, page=page_no, bbox=bbox, path=list(path_stack), spans=spans, source_ref=ref
                    )
                )
                continue
            if typ == "table":
                html = ""
                caption = None
                annotations = []
                for child in _middle_children(block):
                    if child.get("type") in {"table_caption", "table_footnote", "caption"}:
                        value, _ = _inline_text(child.get("content"))
                        annotations.append(value)
                    if child.get('type') == 'table_body':
                        html = child.get('html') or child.get('content') or ''
                    elif child.get("html"):
                        html = child.get("html")
                caption = '\n'.join(annotations) or None
                html = html or block.get("html") or ""
                payload_t = html_table_to_payload(html, clean_text(caption or "") or None)
                payload_t.markdown = cells_to_markdown(payload_t)
                elements.append(
                    TableElement(
                        id=ids.next(), table=payload_t, page=page_no, bbox=bbox, parent_id=parent_id, path=list(path_stack), source_ref=ref
                    )
                )
                continue
            if typ in {"image", "image_body", "chart", "chart_body"}:
                cap = None
                captions = []
                body = block
                for child in _middle_children(block):
                    if child.get('type') in {'image_body', 'chart_body'}:
                        body = child
                    if child.get('type') in {'image_caption', 'image_footnote', 'chart_caption', 'chart_footnote', 'caption'}:
                        value, _ = _inline_text(child.get('content'))
                        if value:
                            captions.append(value)
                cap = '\n'.join(captions) or None
                ref_img = (body.get("img_path") or body.get("image_path")
                           or block.get("img_path") or block.get("image_path"))
                body_text, _ = _inline_text(body.get('content')) if body.get('type') in {'image_body', 'chart_body'} else ('', [])
                elements.append(
                    ImageElement(
                        id=ids.next(),
                        image=ImagePayload(ref=ref_img, caption=cap, ocr_text=body_text or None),
                        page=page_no,
                        bbox=bbox,
                        parent_id=parent_id,
                        path=list(path_stack),
                        source_ref=ref,
                    )
                )
                continue
            if typ == 'code':
                children = _middle_children(block)
                bodies = [c for c in children if c.get('type') in {'code_body', 'algorithm_body'}]
                if bodies:
                    text, _ = _inline_text(bodies[0].get('content'))
                for child in children:
                    if child.get('type') in {'code_caption', 'code_footnote'}:
                        annotation, _ = _inline_text(child.get('content'))
                        if annotation:
                            elements.append(AsideElement(id=ids.next(), text=annotation, subtype=child['type'],
                                page=page_no, bbox=bbox, parent_id=parent_id, path=list(path_stack), source_ref=ref))
                elements.append(CodeElement(
                    id=ids.next(), code=CodePayload(text=text, language=block.get('language') or block.get('guess_lang')),
                    page=page_no, bbox=bbox, parent_id=parent_id, path=list(path_stack), source_ref=ref,
                ))
                continue
            if typ in {'list', 'index'}:
                elements.append(ListElement(
                    id=ids.next(), list=ListPayload(items=_middle_list_items(_middle_children(block))),
                    page=page_no, bbox=bbox, parent_id=parent_id, path=list(path_stack), source_ref=ref,
                ))
                continue
            if typ in {"equation"}:
                elements.append(
                    FormulaElement(
                        id=ids.next(),
                        formula=FormulaPayload(latex=text),
                        page=page_no,
                        bbox=bbox,
                        parent_id=parent_id,
                        path=list(path_stack),
                        source_ref=ref,
                    )
                )
                continue
            if not text:
                continue
            elements.append(
                ParagraphElement(
                    id=ids.next(),
                    text=text,
                    page=page_no,
                    bbox=bbox,
                    spans=spans,
                    parent_id=parent_id,
                    path=list(path_stack),
                    source_ref=ref,
                )
            )
    raw = RawDocument(
        adapter="pdf_mineru",
        parser_version=str(producer),
        elements=elements,
        page_geometry=geom,
        headers=_dedupe_hf(headers),
        footers=_dedupe_hf(footers),
        metadata=DocMetadata(headers=_dedupe_hf(headers), footers=_dedupe_hf(footers)),
        extra={"mineru_tier": tier, "parse_mode": parse_mode},
    )
    return raw


def map_legacy_middle(payload: dict[str, Any], parser_version: str) -> RawDocument:
    items: list[dict[str, Any]] = []
    for page in payload.get("pdf_info") or []:
        page_idx = page.get("page_idx", 0)
        for para in page.get("para_blocks") or page.get("preproc_blocks") or []:
            block = dict(para)
            block["page_idx"] = page_idx
            items.append(block)
    return map_content_list(items, parser_version)


def _dedupe_hf(items: list[HeaderFooter]) -> list[HeaderFooter]:
    seen: set[str] = set()
    out: list[HeaderFooter] = []
    for item in items:
        key = item.text
        if key and key not in seen:
            seen.add(key)
            out.append(item)
    return out
