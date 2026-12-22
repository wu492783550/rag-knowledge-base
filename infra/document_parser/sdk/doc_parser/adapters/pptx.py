from __future__ import annotations

from pathlib import Path
from typing import Any

from doc_parser.adapters.base import ParseOptions, PrecheckResult, RawDocument
from doc_parser.errors import EngineMissing
from doc_parser.schema.document import (
    AsideElement,
    ChartElement,
    ChartPayload,
    DocMetadata,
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
    TableCell,
    TableElement,
    TablePayload,
    TextSpan,
    Link,
)
from doc_parser.util.html_table import cells_to_markdown
from doc_parser.util.ids import IdSeq
from doc_parser.util.text import clean_text
from doc_parser.util.links import classify_url


class PptxAdapter:
    format = "pptx"
    name = "python_pptx"
    _file_type = "pptx"

    def can_handle(self, path: str, precheck: PrecheckResult) -> bool:
        return precheck.file_type == "pptx" or path.lower().endswith(".pptx")

    def quality_hint(self) -> dict[str, Any]:
        return {"implemented": True, "role": "primary", "format": "pptx"}

    def parse(self, path: str, options: ParseOptions) -> RawDocument:
        try:
            from pptx import Presentation
            from pptx.enum.shapes import MSO_SHAPE_TYPE
        except ImportError as exc:
            raise EngineMissing("python-pptx") from exc

        prs = Presentation(path)
        ids = IdSeq()
        elements: list = []
        geometry: list[PageGeometry] = []
        adapter = self.name
        headers: list[HeaderFooter] = []
        seen_hf: set[str] = set()

        for si, slide in enumerate(prs.slides, start=1):
            geometry.append(
                PageGeometry(
                    page=si,
                    width_pt=float(prs.slide_width.pt) if prs.slide_width else 720,
                    height_pt=float(prs.slide_height.pt) if prs.slide_height else 540,
                )
            )
            title = _slide_title(slide)
            parent_id = None
            path_stack = [f"第{si}页"]
            if title:
                parent_id = ids.next()
                path_stack = [f"第{si}页", title]
                elements.append(
                    HeadingElement(
                        id=parent_id,
                        text=title,
                        level=1,
                        spans=_frame_content(slide.shapes.title.text_frame)[1],
                        page=si,
                        path=list(path_stack),
                        source_ref=SourceRef(adapter=adapter, block_id=f"slide{si}-title"),
                    )
                )
            shapes = [shape for shape in slide.shapes if not title or shape != slide.shapes.title]
            if options.verify_office_content and _single_row_text_boxes(shapes):
                shapes.sort(key=lambda shape: shape.left)
            for shape in shapes:
                _emit_shape(shape, si, ids, elements, parent_id, path_stack, adapter, MSO_SHAPE_TYPE,
                            options.enable_chart_extract, allow_scatter=options.verify_office_content)
            notes = _notes(slide)
            if notes:
                elements.append(
                    AsideElement(
                        id=ids.next(),
                        text=notes,
                        subtype="notes",
                        page=si,
                        parent_id=parent_id,
                        path=list(path_stack),
                        source_ref=SourceRef(adapter=adapter, block_id=f"slide{si}-notes"),
                    )
                )
            hf = _placeholder_hf(slide)
            for text in hf:
                if text not in seen_hf:
                    seen_hf.add(text)
                    headers.append(HeaderFooter(text=text, pages="all", bbox_hint="bottom"))

        return RawDocument(
            adapter=self.name,
            parser_version=_pptx_version(),
            elements=elements,
            page_geometry=geometry,
            metadata=DocMetadata(title=Path(path).stem, page_count=len(list(prs.slides)), headers=headers, footers=headers),
            headers=headers,
            footers=[],
        )


def _pptx_version() -> str:
    try:
        import pptx

        return getattr(pptx, "__version__", "python-pptx")
    except Exception:
        return "python-pptx"


def _slide_title(slide: Any) -> str:
    if slide.shapes.title is not None:
        return _frame_content(slide.shapes.title.text_frame)[0]
    return ""


def _notes(slide: Any) -> str:
    try:
        if slide.has_notes_slide:
            return clean_text(slide.notes_slide.notes_text_frame.text)
    except Exception:
        return ""
    return ""


def _placeholder_hf(slide: Any) -> list[str]:
    out = []
    for shape in slide.shapes:
        try:
            if not shape.is_placeholder:
                continue
            idx = shape.placeholder_format.idx
            if idx in {10, 11, 12, 13, 14} and shape.has_text_frame:
                t = clean_text(shape.text)
                if t:
                    out.append(t)
        except Exception:
            continue
    return out


def _single_row_text_boxes(shapes):
    from pptx.enum.shapes import MSO_SHAPE_TYPE
    if len(shapes) < 2 or any(shape.shape_type != MSO_SHAPE_TYPE.TEXT_BOX for shape in shapes):
        return False
    ordered = sorted(shapes, key=lambda shape: shape.left)
    return (max(shape.top for shape in ordered) < min(shape.top + shape.height for shape in ordered)
            and all(a.left + a.width <= b.left for a, b in zip(ordered, ordered[1:])))


def _emit_shape(shape: Any, page: int, ids: IdSeq, elements: list, parent_id: str | None,
                path_stack: list[str], adapter: str, MSO_SHAPE_TYPE: Any, extract_charts=True,
                *, allow_scatter=False) -> None:
    try:
        st = shape.shape_type
    except Exception:
        st = None
    ref = SourceRef(adapter=adapter, block_id=f"slide{page}-{getattr(shape, 'shape_id', ids.n)}")
    if st == MSO_SHAPE_TYPE.GROUP:
        for child in shape.shapes:
            _emit_shape(child, page, ids, elements, parent_id, path_stack, adapter, MSO_SHAPE_TYPE,
                        extract_charts, allow_scatter=allow_scatter)
        return
    if st == MSO_SHAPE_TYPE.TABLE or getattr(shape, "has_table", False):
        table = shape.table
        all_rows = []
        for r, row in enumerate(table.rows):
            all_rows.append([TableCell(text=_frame_content(c.text_frame)[0], row=max(r - 1, 0), col=i,
                                      rowspan=c.span_height, colspan=c.span_width,
                                      links=[s.link for s in _frame_content(c.text_frame)[1] if s.link])
                             for i, c in enumerate(row.cells) if not c.is_spanned])
        headers, rows = all_rows[0], all_rows[1:]
        payload = TablePayload(headers=headers, rows=rows, inferred_header=True,
                               header_row_count=max((c.rowspan for c in headers), default=1),
                               merged_cells=[c.model_dump() for row in all_rows for c in row
                                             if c.rowspan > 1 or c.colspan > 1])
        payload.markdown = cells_to_markdown(payload)
        elements.append(TableElement(id=ids.next(), table=payload, page=page, parent_id=parent_id, path=list(path_stack), source_ref=ref))
        return
    if st == MSO_SHAPE_TYPE.PICTURE or st == MSO_SHAPE_TYPE.LINKED_PICTURE:
        ref_img = None
        try:
            from doc_parser.infra.storage import save_image
            ref_img = save_image(shape.image.blob, '.' + shape.image.ext)
        except Exception:
            ref_img = None
        elements.append(
            ImageElement(
                id=ids.next(),
                image=ImagePayload(ref=ref_img),
                page=page,
                parent_id=parent_id,
                path=list(path_stack),
                source_ref=ref,
            )
        )
        return
    if st == MSO_SHAPE_TYPE.CHART:
        from doc_parser.adapters.office_charts import category_chart_data
        data = category_chart_data(shape.chart._chartSpace.xml, allow_scatter=allow_scatter) if extract_charts else None
        elements.append(
            ChartElement(
                id=ids.next(),
                chart=ChartPayload(kind="native", data=data),
                page=page,
                parent_id=parent_id,
                path=list(path_stack),
                source_ref=ref,
            )
        )
        return
    if getattr(shape, "has_text_frame", False):
        text, spans = _frame_content(shape.text_frame)
        if not text:
            return
        if shape == getattr(shape, "part", None):
            return
        if any(p.level and p.level > 0 for p in shape.text_frame.paragraphs):
            items = [ListItem(text=content, spans=item_spans)
                     for p in shape.text_frame.paragraphs for content, item_spans in [_paragraph_content(p)] if content]
            elements.append(
                ListElement(
                    id=ids.next(),
                    list=ListPayload(items=items),
                    page=page,
                    parent_id=parent_id,
                    path=list(path_stack),
                    source_ref=ref,
                )
            )
            return
        elements.append(
            ParagraphElement(
                id=ids.next(),
                text=text,
                spans=spans,
                page=page,
                parent_id=parent_id,
                path=list(path_stack),
                source_ref=ref,
            )
        )


def _paragraph_content(paragraph):
    from pptx.oxml.ns import qn
    text = clean_text(paragraph.text)
    spans = []
    cursor = 0
    for run in paragraph.runs:
        label = clean_text(run.text)
        start = text.find(label, cursor) if label else -1
        if start >= 0:
            cursor = start + len(label)
        properties = run._r.rPr
        click = properties.find(qn('a:hlinkClick')) if properties is not None else None
        # Next/previous-slide actions have no relationship and no external URL.
        url = run.hyperlink.address if click is not None and click.get(qn('r:id')) else None
        if url:
            spans.append(TextSpan(text=label, start=max(start, 0), end=max(start, 0) + len(label),
                                  link=Link(url=url, kind=classify_url(url))))
    return text, spans


def _frame_content(frame):
    texts, spans = [], []
    offset = 0
    for paragraph in frame.paragraphs:
        text, linked = _paragraph_content(paragraph)
        for span in linked:
            spans.append(span.model_copy(update={'start': offset + span.start, 'end': offset + span.end}))
        texts.append(text)
        offset += len(text) + 1
    joined = '\n'.join(texts)
    leading = len(joined) - len(joined.lstrip())
    spans = [span.model_copy(update={'start': span.start - leading, 'end': span.end - leading}) for span in spans]
    return joined.strip(), spans
