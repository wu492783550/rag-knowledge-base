from __future__ import annotations

from pathlib import Path
from typing import Any

from doc_parser.adapters.base import ParseOptions, PrecheckResult, RawDocument
from doc_parser.errors import EngineMissing, ParserError
from doc_parser.schema.document import (
    AsideElement,
    CodeElement,
    CodePayload,
    DocMetadata,
    HeaderFooter,
    HeadingElement,
    ImageElement,
    ImagePayload,
    Link,
    ListElement,
    ListItem,
    ListPayload,
    ParagraphElement,
    SourceRef,
    TableCell,
    TableElement,
    TablePayload,
    TableCellLocation,
    TextSpan,
)
from doc_parser.util.html_table import cells_to_markdown
from doc_parser.util.ids import IdSeq
from doc_parser.util.links import classify_url
from doc_parser.util.text import clean_text


class DocxAdapter:
    format = "docx"
    name = "python_docx"
    _file_type = "docx"

    def can_handle(self, path: str, precheck: PrecheckResult) -> bool:
        return precheck.file_type == "docx" or path.lower().endswith(".docx")

    def quality_hint(self) -> dict[str, Any]:
        return {"implemented": True, "role": "primary", "format": "docx"}

    def parse(self, path: str, options: ParseOptions) -> RawDocument:
        try:
            import docx
            from docx.oxml.ns import qn
        except ImportError as exc:
            raise EngineMissing("python-docx") from exc

        from doc_parser.adapters.docx_numbering import ParagraphNumbering
        document = docx.Document(path)
        numbering = ParagraphNumbering(document)
        ids = IdSeq()
        elements: list = []
        path_stack: list[str] = []
        parent_id: str | None = None
        adapter = self.name
        last_list_key = None
        warnings: list[str] = []

        def images_in(para, location, image_parent):
            from doc_parser.infra.storage import save_image
            found = []
            for index, blip in enumerate(para._p.iter(qn('a:blip'))):
                rid = blip.get(qn('r:embed'))
                if not rid:
                    warnings.append(f'docx_image_review:{location}:linked_image')
                    continue
                part = para.part.related_parts[rid]
                ref = save_image(part.blob, Path(str(part.partname)).suffix)
                found.append(ImageElement(
                    id=ids.next(), image=ImagePayload(ref=ref), parent_id=image_parent,
                    path=list(path_stack), source_ref=SourceRef(adapter=adapter, block_id=f'{location}:image:{index}:{rid}'),
                ))
            return found

        def append_images(para):
            elements.extend(images_in(para, f'body:{body_index}', parent_id))

        from docx.table import Table
        verified = options.verify_office_content
        for body_index, para in enumerate(_iter_blocks(document.element.body, document, verified)):
            if isinstance(para, Table):
                table_id = ids.next()
                table_images = []

                def collect_image(paragraph, location):
                    import re
                    match = re.search(r':row:(\d+):cell:(\d+)', location)
                    found = images_in(paragraph, location, table_id)
                    for image in found:
                        if match:
                            image.image.table_cell = TableCellLocation(table_id=table_id,
                                row=int(match.group(1)), col=int(match.group(2)))
                    table_images.extend(found)

                payload = _docx_table(para, warnings=warnings, image_callback=collect_image,
                                      location=f'body:{body_index}', numbering=numbering,
                                      preserve_single_row=options.preserve_docx_single_row,
                                      preserve_unmarked_rows=options.preserve_docx_unmarked_rows,
                                      verified=verified)
                payload.markdown = cells_to_markdown(payload)
                elements.append(TableElement(
                    id=table_id, table=payload, parent_id=parent_id,
                    path=list(path_stack), source_ref=SourceRef(adapter=adapter, block_id=f"body:{body_index}"),
                ))
                elements.extend(table_images)
                continue
            text, spans = _paragraph_content(para, warnings, verified)
            marker, num, outline = numbering.resolve(para, warnings)
            style = (para.style.name if para.style is not None else "") or ""
            if style.lower() in {'code', 'source code', 'preformatted'} and text.strip():
                elements.append(CodeElement(id=ids.next(), code=CodePayload(text=(marker or '') + text),
                    parent_id=parent_id, path=list(path_stack),
                    source_ref=SourceRef(adapter=adapter, block_id=f'body:{body_index}')))
                append_images(para)
                continue
            text = clean_text(text)
            if not text:
                append_images(para)
                continue
            level = min(outline, 6) if outline else _heading_level(style, para)
            ref = SourceRef(adapter=adapter, block_id=f"body:{body_index}")
            if level:
                if marker:
                    text = marker + text
                    for span in spans:
                        span.start += len(marker)
                        span.end += len(marker)
                eid = ids.next()
                path_stack = path_stack[: level - 1] + [text]
                parent_id = eid
                elements.append(
                    HeadingElement(
                        id=eid,
                        text=text,
                        level=level,
                        path=list(path_stack),
                        spans=spans,
                        source_ref=ref,
                    )
                )
            elif num is not None:
                key = (num['num_id'], num['level'], parent_id)
                if elements and isinstance(elements[-1], ListElement) and last_list_key == key:
                    elements[-1].list.items.append(ListItem(text=text, spans=spans, marker=marker))
                    elements[-1].source_ref.block_id += f',body:{body_index}'
                    append_images(para)
                    continue
                elements.append(
                    ListElement(
                        id=ids.next(),
                        list=ListPayload(ordered=num['format'] not in ('bullet', 'none'), start=num['value'], items=[ListItem(text=text, spans=spans, marker=marker)]),
                        parent_id=parent_id,
                        path=list(path_stack),
                        source_ref=ref,
                    )
                )
                last_list_key = key
            else:
                elements.append(
                    ParagraphElement(
                        id=ids.next(),
                        text=text,
                        spans=spans,
                        parent_id=parent_id,
                        path=list(path_stack),
                        source_ref=ref,
                    )
                )

            append_images(para)

        headers, footers = _headers_footers(document, verified)
        from doc_parser.adapters.docx_notes import extract_footnotes
        notes = extract_footnotes(document, ids, elements, warnings)
        elements.extend(notes)
        if verified:
            for kind, parts, label in (('header', headers, '页眉'), ('footer', footers, '页脚')):
                for index, part in enumerate(parts, 1):
                    elements.append(AsideElement(id=ids.next(), text=f'{label}：{part.text}',
                        subtype=kind, source_ref=SourceRef(adapter=adapter, block_id=f'{kind}:{index}')))

        core = document.core_properties
        metadata = DocMetadata(
            title=core.title or Path(path).stem,
            author=core.author or None,
            created_at=str(core.created) if core.created else None,
            headers=headers,
            footers=footers,
        )
        return RawDocument(
            adapter=self.name,
            parser_version=_docx_version(),
            elements=elements,
            metadata=metadata,
            headers=headers,
            footers=footers,
            extra={'enhancer_warnings': list(dict.fromkeys(warnings))},
        )


def _docx_version() -> str:
    try:
        import docx

        return getattr(docx, "__version__", "python-docx")
    except Exception:
        return "python-docx"


def _heading_level(style: str, para: Any) -> int | None:
    name = style.lower()
    if name.startswith("heading"):
        digits = "".join(ch for ch in style if ch.isdigit())
        return max(1, min(int(digits or "1"), 6))
    try:
        val = para._p.pPr.outlineLvl.val  # type: ignore[attr-defined]
        return max(1, min(int(val) + 1, 6))
    except Exception:
        return None


def _control_children(container, verified=False):
    """Unwrap controls at body, paragraph, row, or cell level in place."""
    from docx.oxml.ns import qn
    for child in container:
        if child.tag == qn('w:sdt'):
            content = child.find(qn('w:sdtContent'))
            if content is not None:
                yield from _control_children(content, verified)
        elif verified and child.tag in {qn('w:ins'), qn('w:moveTo')}:
            yield from _control_children(child, verified)
        else:
            yield child


def _iter_blocks(container, parent, verified=False):
    """Walk block controls in place, preserving the ordinary p/table order."""
    from docx.oxml.ns import qn
    from docx.table import Table
    from docx.text.paragraph import Paragraph
    for child in _control_children(container, verified):
        if child.tag == qn('w:p'):
            yield Paragraph(child, parent)
        elif child.tag == qn('w:tbl'):
            yield Table(child, parent)


def _textboxes(container):
    from docx.oxml.ns import qn
    for child in container:
        if child.tag == qn('w:txbxContent'):
            yield child
        else:
            yield from _textboxes(child)


def _paragraph_content(para: Any, warnings: list[str] | None = None,
                       verified=False) -> tuple[str, list[TextSpan]]:
    from docx.oxml.ns import qn
    from docx.text.run import Run
    from doc_parser.adapters.docx_math import omml_to_latex, omml_text, UnsupportedMath

    parts: list[str] = []
    spans: list[TextSpan] = []
    warnings = warnings if warnings is not None else []

    def append(text, link=None, styles=None, kind='text'):
        if not text:
            return
        if (styles in (['sup'], ['sub']) and parts and spans
                and spans[-1].styles == styles and spans[-1].link == link
                and spans[-1].text == parts[-1]):
            # Word can split one exponent/index across runs during formatting edits.
            merged = parts[-1][:-1] + text[2:]
            parts[-1] = merged
            spans[-1].text = merged
            spans[-1].end = spans[-1].start + len(merged)
            return
        start = sum(map(len, parts))
        parts.append(text)
        spans.append(TextSpan(text=text, start=start, end=start + len(text),
                              link=link, styles=styles or [], kind=kind))

    def walk(container, link=None, paragraph=para):
        for child in container:
            if child.tag == qn('w:r'):
                styles = []
                # Resolve direct formatting, character style, then paragraph style.
                fonts = [Run(child, paragraph).font]
                for style in (Run(child, paragraph).style, paragraph.style):
                    seen = set()
                    while style is not None and style.style_id not in seen:
                        seen.add(style.style_id)
                        fonts.append(style.font)
                        style = style.base_style
                for font in fonts:
                    if font.superscript is not None or font.subscript is not None:
                        if font.superscript:
                            styles = ['sup']
                        elif font.subscript:
                            styles = ['sub']
                        break
                for node in child:
                    if node.tag == qn('w:footnoteReference'):
                        fid = node.get(qn('w:id'))
                        if fid is None:
                            warnings.append('docx_footnote_review:reference_without_id')
                        else:
                            append(f'[^fn{fid}]', link)
                        continue
                    text = (node.text or '' if node.tag == qn('w:t') else '\t' if node.tag == qn('w:tab')
                            else '\n' if node.tag in {qn('w:br'), qn('w:cr')} else '')
                    if text and styles:
                        text = ('^{' if styles == ['sup'] else '_{') + text + '}'
                    append(text, link, styles)
                for box in _textboxes(child):
                    from docx.text.paragraph import Paragraph
                    for block in box.iter(qn('w:p')):
                        # Nested boxes are handled by their enclosing run, once.
                        if next((a for a in block.iterancestors() if a.tag == qn('w:txbxContent')), None) is box:
                            walk(block, link, Paragraph(block, paragraph._parent))
            elif child.tag == qn('w:hyperlink'):
                rel = child.get(qn('r:id'))
                url = ''
                if rel and paragraph.part:
                    try:
                        url = paragraph.part.rels[rel].target_ref
                    except Exception:
                        url = child.get(qn('w:anchor')) or ''
                else:
                    url = child.get(qn("w:anchor")) or ""
                if url and not url.startswith(('http', 'mailto', '#')):
                    url = '#' + url if '://' not in url else url
                # One destination per hyperlink, even if formatting splits its runs.
                start = sum(map(len, parts))
                walk(child, paragraph=paragraph)
                label = ''.join(parts)[start:]
                if label:
                    spans.append(TextSpan(text=label, start=start, end=start + len(label),
                                          link=Link(url=url, kind=classify_url(url))))
            elif child.tag == qn('w:sdt'):
                content = child.find(qn('w:sdtContent'))
                if content is not None:
                    walk(content, link, paragraph)
            elif verified and child.tag in {qn('w:ins'), qn('w:moveTo')}:
                walk(child, link, paragraph)
            elif child.tag in {qn('m:oMath'), qn('m:oMathPara')}:
                try:
                    latex = omml_to_latex(child)
                except UnsupportedMath as exc:
                    warnings.append(f'docx_math_review:{exc}')
                    append('[unconverted math: ' + omml_text(child) + ']', link)
                else:
                    display = child.tag == qn('m:oMathPara')
                    append(('\n$$' if display else '$') + latex + ('$$\n' if display else '$'), link, kind='formula')
    walk(para._p)
    return "".join(parts), spans


def _docx_table(table: Any, depth: int = 0, *, warnings=None, image_callback=None,
                location='table', numbering=None, preserve_single_row=False,
                preserve_unmarked_rows=False, verified=False) -> TablePayload:
    from docx.oxml.ns import qn
    from docx.table import _Cell
    from docx.table import Table
    from doc_parser.exporters.tables import render_table
    if depth > 8:
        raise ParserError('TOO_LARGE', 'Nested table depth exceeds 8')
    rows = []
    vertical = {}
    explicit_headers = 0
    for r, tr in enumerate(child for child in _control_children(table._tbl, verified) if child.tag == qn('w:tr')):
        cells = []
        col = int(tr.trPr.gridBefore.val) if tr.trPr is not None and tr.trPr.gridBefore is not None else 0
        header = tr.trPr.find(qn('w:tblHeader')) if tr.trPr is not None else None
        if header is not None and explicit_headers == r and (
            not preserve_unmarked_rows or header.get(qn('w:val')) in (None, 'true', '1', 'on')
        ):
            explicit_headers += 1
        for tc in (child for child in _control_children(tr, verified) if child.tag == qn('w:tc')):
            span = tc.grid_span
            merge = tc.vMerge
            if merge == 'continue' and col in vertical:
                vertical[col].rowspan += 1
            else:
                content = []
                links = []
                cell_parent = _Cell(tc, table)
                for block_index, block in enumerate(_iter_blocks(tc, cell_parent, verified)):
                    block_location = f'{location}:row:{r}:cell:{col}:block:{block_index}'
                    if isinstance(block, Table):
                        content.append(render_table(_docx_table(block, depth + 1, warnings=warnings,
                            image_callback=image_callback, location=block_location, numbering=numbering,
                            preserve_single_row=preserve_single_row,
                            preserve_unmarked_rows=preserve_unmarked_rows, verified=verified), records=True))
                    else:
                        text, spans = _paragraph_content(block, warnings, verified)
                        if numbering:
                            marker, _, _ = numbering.resolve(block, warnings)
                            text = (marker or '') + text
                        content.append(text)
                        links.extend(span.link for span in spans if span.link)
                        if image_callback:
                            image_callback(block, block_location)
                cell = TableCell(text=clean_text('\n'.join(content)), row=r, col=col, colspan=span, links=links)
                cells.append(cell)
                for c in range(col, col + span):
                    if merge == 'restart':
                        vertical[c] = cell
                    else:
                        vertical.pop(c, None)
            col += span
        rows.append(cells)
    headers = rows[0] if rows else []
    merged = [c.model_dump() for row in rows for c in row if c.rowspan > 1 or c.colspan > 1]
    if verified and rows and not merged:
        width = max((cell.col + 1 for row in rows for cell in row), default=0)
        if width * len(rows) > 200_000:
            raise ParserError('TOO_LARGE', 'Expanded Word table exceeds cell budget')
        for index, row in enumerate(rows):
            cells = {cell.col: cell for cell in row}
            rows[index] = [cells[c] if c in cells else TableCell(text='', row=index, col=c) for c in range(width)]
        headers = rows[0]
    if preserve_unmarked_rows and rows and not explicit_headers:
        return TablePayload(rows=rows, header_row_count=0, merged_cells=merged)
    if preserve_single_row and len(rows) == 1 and not explicit_headers and any(
        cell.content_text().strip() for cell in headers
    ):
        return TablePayload(rows=rows, header_row_count=0,
                            merged_cells=[cell.model_dump() for cell in headers if cell.colspan > 1])
    count = explicit_headers or max((c.rowspan for c in headers), default=1)
    return TablePayload(headers=headers, rows=rows[1:], inferred_header=not bool(explicit_headers),
                        header_row_count=count,
                        merged_cells=merged)


def _headers_footers(document: Any, verified=False) -> tuple[list[HeaderFooter], list[HeaderFooter]]:
    headers: list[HeaderFooter] = []
    footers: list[HeaderFooter] = []
    seen_h: set[str] = set()
    seen_f: set[str] = set()
    for section in document.sections:
        for part, bucket, seen, hint in (
            (section.header, headers, seen_h, "top"),
            (section.first_page_header, headers, seen_h, "top"),
            (section.footer, footers, seen_f, "bottom"),
            (section.first_page_footer, footers, seen_f, "bottom"),
        ):
            try:
                text = clean_text("\n".join(
                    _paragraph_content(p, verified=True)[0] if verified else p.text for p in part.paragraphs
                ))
            except Exception:
                continue
            if text and text not in seen:
                seen.add(text)
                bucket.append(HeaderFooter(text=text, pages="all", bbox_hint=hint))  # type: ignore[arg-type]
    return headers, footers


