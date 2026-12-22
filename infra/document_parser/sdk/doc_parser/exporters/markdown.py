"""Chunker input plus element-level provenance; no chunking happens here."""
from __future__ import annotations

import re
from pathlib import Path

from pydantic import BaseModel, ConfigDict, Field

from doc_parser.errors import ParserError
from doc_parser.exporters.tables import render_table
from doc_parser.schema.document import Document, SourceRef, TablePayload, IndexingPolicy
from doc_parser.util.html_table import cells_to_markdown
from doc_parser.util.table_fragments import fragment_problem
from doc_parser.util.linked_text import with_span_links, with_links
from doc_parser.validator.content import content_review_reasons, image_description, image_has_content, chart_has_content

RENDERER_VERSION = 'structured-markdown-v5'


class MarkdownSource(BaseModel):
    model_config = ConfigDict(extra='forbid')
    element_id: str
    kind: str
    start: int
    end: int
    page: int | None = None
    page_span: tuple[int, int] | None = None
    bbox: list[float] | None = None
    heading_path: list[str] = Field(default_factory=list)
    source_ref: SourceRef | None = None
    fragment_id: str | None = None
    table_row_range: tuple[int, int] | None = None
    table_cells: list[dict] | None = None


class ChunkingDocument(BaseModel):
    model_config = ConfigDict(extra='forbid')
    doc_id: str
    source_name: str
    source_sha256: str
    markdown: str
    renderer_version: str = RENDERER_VERSION
    schema_version: str
    parser_adapter: str
    parser_version: str
    sources: list[MarkdownSource] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)
    ready_for_indexing: bool
    review_reasons: list[str] = Field(default_factory=list)
    quality_score: float | None = None
    indexing_policy: IndexingPolicy = Field(default_factory=IndexingPolicy)

    def sources_for_range(self, start: int, end: int) -> list[MarkdownSource]:
        """Intersect a half-open range in the original Markdown with its sources.

        Returned offsets remain relative to this Markdown, clipped to the query.
        Physical locations describe the whole source element, not individual glyphs.
        """
        if (type(start) is not int or type(end) is not int
                or not 0 <= start <= end <= len(self.markdown)):
            raise ParserError('INVALID_SOURCE_RANGE', 'Expected Unicode offsets within the original Markdown')
        if start == end:
            return []
        return [source.model_copy(deep=True, update={'start': max(start, source.start), 'end': min(end, source.end)})
                for source in self.sources if source.start < end and start < source.end]


def _render_list(items, ordered=False, start=1, indent=0):
    lines = []
    for index, item in enumerate(items, start):
        marker = item.marker if item.marker is not None else (f'{index}. ' if ordered else '- ')
        parts = with_span_links(item.text, item.spans).splitlines() or ['']
        lines.append(' ' * indent + marker + parts[0])
        continuation = indent + len(marker)
        lines.extend(' ' * continuation + line for line in parts[1:])
        if item.children:
            lines.extend(_render_list(item.children, indent=continuation))
    return lines


def _render(el, warnings, *, image_text_in_elements=None):
    kind = el.type
    if kind == 'link':
        return with_links(el.text.strip() or '链接', [el.link])
    if kind == 'heading':
        return '#' * el.level + ' ' + ' '.join(with_span_links(el.text, el.spans).splitlines()).strip()
    if kind == 'footnote':
        text = with_span_links(el.text, el.spans).strip()
        return f'[^fn{el.marker}]: ' + text.replace('\n', '\n    ')
    if kind in {'paragraph', 'aside'}:
        return with_span_links(el.text, el.spans).strip()
    if kind == 'table':
        if el.table.inferred_header:
            warnings.append(f'table_header_inferred:{el.id}')
        return render_table(el.table)
    if kind == 'list':
        return '\n'.join(_render_list(el.list.items, el.list.ordered, el.list.start))
    if kind == 'code':
        # Longer fences keep literal fences inside code from closing the wrapper.
        longest = max((len(m) for m in re.findall(r'`+', el.code.text)), default=0)
        fence = '`' * max(3, longest + 1)
        language = re.sub(r'[^\w.+-]', '', el.code.language or '')
        text = el.code.text
        return fence + language + '\n' + text + ('' if text.endswith('\n') else '\n') + fence
    if kind == 'formula':
        return '$$\n' + el.formula.latex + '\n$$'
    if kind == 'image':
        if el.image.is_decorative:
            return ''
        suppress_ocr = el.image.text_in_elements if image_text_in_elements is None else image_text_in_elements
        suppress_vlm = suppress_ocr and el.image.table_cell is not None and el.image.vlm_verified
        parts = [s.strip() for s in (el.image.caption,
            None if suppress_ocr else el.image.ocr_text,
            None if suppress_vlm else image_description(el.image)) if s and s.strip()]
        if not image_has_content(el.image):
            warnings.append(f'image_content_missing:{el.id}')
        return '\n\n'.join(dict.fromkeys(parts))
    if kind == 'chart':
        if chart_has_content(el.chart):
            return render_table(TablePayload(headers=el.chart.data.headers, rows=el.chart.data.rows))
        warnings.append(f'chart_content_missing:{el.id}')
        return ''
    if kind == 'page_break':
        return ''
    raise ParserError('UNSUPPORTED_ELEMENT', kind)


def to_chunking_document(doc: Document, *, source_name: str | None = None, allow_review: bool = False,
                         continuous_tables: bool = False) -> ChunkingDocument:
    """Export ordered Markdown. Error/partial ASTs cannot silently enter an index.

    Source ranges cover rendered elements in Markdown (Unicode offsets), including
    synthetic wrappers. They are not source-file character ranges or chunk citations.
    """
    errors = [e for e in doc.errors if e.severity == 'error']
    if errors:
        raise ParserError('PARSE_INCOMPLETE', 'Document has parse errors: ' + ', '.join(e.code for e in errors))
    warnings = list(doc.parse_info.warnings)
    warnings.extend(f'{e.code}:{e.message}' for e in doc.errors)
    parts, sources = [], []
    offset = 0
    seen = set()
    from doc_parser.util.table_images import bound_image_text_present
    tables = {el.id: el.table for el in doc.elements if el.type == 'table'}
    for el in doc.elements:
        if el.id in seen:
            raise ParserError('INVALID_AST', 'Duplicate element IDs')
        seen.add(el.id)
        rendered = []
        if el.type == 'table' and el.table.fragments and not fragment_problem(el.table):
            lines = cells_to_markdown(el.table).split('\n') if continuous_tables else None
            for fragment in el.table.fragments:
                if lines is None:
                    payload = el.table.model_copy(deep=True, update={
                        'rows': el.table.rows[fragment.row_start:fragment.row_end], 'fragments': [],
                    })
                    text = render_table(payload, records=True)
                else:
                    start = fragment.row_start + 2 if fragment.row_start else 0
                    text = '\n'.join(lines[start:fragment.row_end + 2])
                    if start == 0 and el.table.caption:
                        text = el.table.caption + '\n\n' + text
                separator = '\n' if lines is not None and fragment.row_start else '\n\n'
                rendered.append((text, separator, dict(page=fragment.page,
                    page_span=fragment.page_span, bbox=fragment.bbox, source_ref=fragment.source_ref,
                    fragment_id=fragment.fragment_id, table_row_range=(fragment.row_start, fragment.row_end))))
            if el.table.inferred_header:
                warnings.append(f'table_header_inferred:{el.id}')
        else:
            suppressed = None
            if el.type == 'image' and el.image.table_cell is not None:
                suppressed = el.image.text_in_elements and bound_image_text_present(el, tables)
            rendered.append((_render(el, warnings, image_text_in_elements=suppressed), '\n\n', dict(page=el.page, page_span=el.page_span,
                                                       bbox=el.bbox, source_ref=el.source_ref)))
        for text, separator, location in rendered:
            if not text.strip():
                if el.type not in {'page_break', 'image', 'chart'}:
                    warnings.append(f'empty_element:{el.id}')
                continue
            if parts:
                parts.append(separator)
                offset += len(separator)
            if el.type == "table":
                fragment = next((part for part in el.table.fragments
                                 if part.fragment_id == location.get("fragment_id")), None)
                headers = fragment.repeated_headers if fragment and fragment.repeated_headers else el.table.headers
                cells = [c.model_dump(include={"text", "page", "bbox", "row", "col", "rowspan", "colspan", "is_header", "reread"}, exclude_none=True)
                         for row in [headers, *el.table.rows] for c in row
                         if c.bbox and c.page == location.get("page")]
                if cells:
                    location["table_cells"] = cells
            sources.append(MarkdownSource(element_id=el.id, kind=el.type, start=offset, end=offset + len(text),
                heading_path=el.path, **location))
            parts.append(text)
            offset += len(text)
    if not parts:
        raise ParserError('EMPTY_EXTRACT', 'No readable content to send to the chunker')
    from doc_parser.validator.quality import evaluate
    from doc_parser.infra.config import ValidatorConfig
    reasons = []
    # Nested AST models are mutable, including after deserialization. Reassess
    # their current content rather than trusting a stored passing status.
    policy = doc.parse_info.quality_thresholds
    report = evaluate(doc, thresholds=ValidatorConfig.model_validate(policy or {}))
    score = report.score
    reasons.extend(i['code'] for i in report.issues if i.get('severity') == 'error')
    if policy is None and doc.parse_info.quality_status == 'review_required':
        # Legacy/manual rejection has no reproducible policy; keep it fail-closed.
        reasons.extend(doc.parse_info.quality_issues or ['LOW_QUALITY'])
        if doc.parse_info.quality_score is not None:
            score = min(score, doc.parse_info.quality_score)
    reasons.extend(content_review_reasons(doc, warnings))
    reasons = list(dict.fromkeys(reasons))
    if reasons and not allow_review:
        raise ParserError('QUALITY_REVIEW_REQUIRED', 'Review required: ' + ', '.join(reasons))
    return ChunkingDocument(
        doc_id=doc.doc_id, source_name=source_name or Path(doc.source.path).name,
        source_sha256=doc.source.sha256, markdown=''.join(parts), sources=sources,
        schema_version=doc.schema_version, parser_adapter=doc.parse_info.adapter,
        parser_version=doc.parse_info.parser_version, warnings=list(dict.fromkeys(warnings)),
        ready_for_indexing=not reasons, review_reasons=reasons, quality_score=score,
        indexing_policy=doc.parse_info.indexing_policy.model_copy(deep=True),
    )
