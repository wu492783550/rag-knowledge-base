from __future__ import annotations

from pathlib import Path
from typing import Any

from doc_parser.adapters.base import ParseOptions, PrecheckResult, RawDocument
from doc_parser.errors import EngineMissing, ParserError
from doc_parser.schema.document import (
    ChartElement,
    ChartPayload,
    DocMetadata,
    HeadingElement,
    ImageElement,
    ImagePayload,
    Link,
    SourceRef,
    TableCell,
    TableElement,
    TablePayload,
    CellRangeRef,
)
from doc_parser.util.html_table import cells_to_markdown
from doc_parser.util.ids import IdSeq
from doc_parser.util.links import classify_url
from doc_parser.util.text import clean_text


MAX_TABLE_CELLS = 200_000


def _check_merge_budget(path):
    """Check declared spans before openpyxl creates every merged placeholder."""
    from openpyxl import load_workbook
    from openpyxl.utils.cell import range_boundaries
    from openpyxl.xml.functions import iterparse

    workbook = load_workbook(path, read_only=True, keep_links=False)
    try:
        remaining = MAX_TABLE_CELLS
        for sheet in workbook.worksheets:
            with sheet._get_source() as source:
                for _, element in iterparse(source):
                    if element.tag == '{http://schemas.openxmlformats.org/spreadsheetml/2006/main}mergeCell':
                        left, top, right, bottom = range_boundaries(element.attrib['ref'])
                        remaining -= (right - left + 1) * (bottom - top + 1)
                        if remaining < 0:
                            raise ParserError('TOO_LARGE', 'Expanded workbook merges exceed cell budget')
                    element.clear()
    finally:
        workbook.close()


class XlsxAdapter:
    format = "xlsx"
    name = "openpyxl"
    _file_type = "xlsx"

    def can_handle(self, path: str, precheck: PrecheckResult) -> bool:
        return precheck.file_type == "xlsx" or path.lower().endswith(".xlsx")

    def quality_hint(self) -> dict[str, Any]:
        return {"implemented": True, "role": "primary", "format": "xlsx"}

    def parse(self, path: str, options: ParseOptions) -> RawDocument:
        try:
            from openpyxl import load_workbook
        except ImportError as exc:
            raise EngineMissing("openpyxl") from exc

        _check_merge_budget(path)
        wb = load_workbook(path, data_only=True, read_only=False)
        try:
            formulas = load_workbook(path, data_only=False, read_only=False)
            try:
                return self._parse_workbook(path, options, wb, formulas)
            finally:
                formulas.close()
        finally:
            wb.close()

    def _parse_workbook(self, path, options, wb, formulas):
        from openpyxl.utils.cell import get_column_letter
        ids = IdSeq()
        elements: list = []
        adapter = self.name
        warnings = []
        calculation = formulas.calculation
        cache_needs_review = options.verify_office_content and calculation is not None and (
            calculation.fullCalcOnLoad or calculation.forceFullCalc
            or calculation.calcCompleted is False or calculation.calcMode == 'manual'
        )

        for sheet in wb.worksheets:
            if sheet.sheet_state != "visible" and not options.include_hidden_sheets:
                continue
            heading_id = ids.next()
            path_stack = [sheet.title]
            elements.append(
                HeadingElement(
                    id=heading_id,
                    text=sheet.title,
                    level=1,
                    path=list(path_stack),
                    source_ref=SourceRef(adapter=adapter, block_id=f"sheet:{sheet.title}", sheet_name=sheet.title),
                )
            )
            bounds = _content_bounds(formulas[sheet.title])
            payload = (_sheet_table(sheet, formulas[sheet.title], warnings, bounds,
                                    cache_needs_review=cache_needs_review) if bounds else TablePayload())
            table_id = None
            if payload.headers or payload.rows:
                payload.markdown = cells_to_markdown(payload)
                table_id = ids.next()
                elements.append(
                    TableElement(
                        id=table_id,
                        table=payload,
                        parent_id=heading_id,
                        path=list(path_stack),
                        source_ref=SourceRef(adapter=adapter, block_id=f"used:{sheet.title}", sheet_name=sheet.title,
                            cell_ranges=[CellRangeRef(sheet_name=sheet.title,
                                cell_range=f'{get_column_letter(bounds[1])}{bounds[0]}:{get_column_letter(bounds[3])}{bounds[2]}')]),
                    )
                )
            for image_index, image in enumerate(getattr(sheet, "_images", []) or []):
                from doc_parser.infra.storage import save_image
                try:
                    ref = save_image(image._data(), '.' + image.format)
                except Exception:
                    ref = None  # Retain an unreadable image so export requires review.
                image_id = ids.next()
                ranges = []
                anchor = getattr(image.anchor, '_from', None)
                if anchor is not None:
                    address = f'{get_column_letter(anchor.col+1)}{anchor.row+1}'
                    end = getattr(image.anchor, 'to', None)
                    if end is not None:
                        address += f':{get_column_letter(end.col+1)}{end.row+1}'
                    ranges = [CellRangeRef(sheet_name=sheet.title, cell_range=address)]
                    if table_id is not None:
                        warnings.append(f'table_image_review:{image_id}:floating_anchor')
                elements.append(
                    ImageElement(
                        id=image_id,
                        image=ImagePayload(ref=ref),
                        parent_id=heading_id,
                        path=list(path_stack),
                        source_ref=SourceRef(adapter=adapter, block_id=f'image:{sheet.title}:{image_index}',
                                             sheet_name=sheet.title, cell_ranges=ranges, parse_mode='floating_anchor'),
                    )
                )
            from doc_parser.adapters.office_charts import xlsx_chart_data
            for index, chart in enumerate(sheet._charts):
                ranges = []
                try:
                    data = xlsx_chart_data(chart, wb, formulas, options.include_hidden_sheets,
                                           source_ranges=ranges) if options.enable_chart_extract else None
                except (ValueError, TypeError, KeyError, AttributeError):
                    data = None
                elements.append(ChartElement(
                    id=ids.next(), chart=ChartPayload(kind="native", data=data),
                    parent_id=heading_id, path=list(path_stack),
                    source_ref=SourceRef(adapter=adapter, block_id=f'chart:{sheet.title}:{index+1}',
                                         sheet_name=sheet.title, cell_ranges=ranges),
                ))

        title = Path(path).stem
        try:
            title = wb.properties.title or title
        except Exception:
            pass
        return RawDocument(
            adapter=self.name,
            parser_version=_openpyxl_version(),
            elements=elements,
            metadata=DocMetadata(title=title, page_count=len(wb.worksheets)),
            extra={"sheets": [s.title for s in wb.worksheets], "enhancer_warnings": warnings},
        )


def _openpyxl_version() -> str:
    try:
        import openpyxl

        return openpyxl.__version__
    except Exception:
        return "openpyxl"


def _cell_text(value: Any) -> str:
    if value is None:
        return ""
    return clean_text(str(value))


def _content_bounds(sheet):
    # iter_rows() creates missing cells throughout the worksheet rectangle.
    # Work only from stored, meaningful cells, including uncached formulas.
    points = [pos for pos, cell in sheet._cells.items() if cell.value is not None or cell.hyperlink]
    if not points:
        return None
    for merged in sheet.merged_cells.ranges:
        if sheet.cell(merged.min_row, merged.min_col).value is not None:
            points.append((merged.max_row, merged.max_col))
    rows, cols = zip(*points)
    return min(rows), min(cols), max(rows), max(cols)


def _sheet_table(sheet, formulas=None, warnings=None, bounds=None, *, cache_needs_review=False):
    from openpyxl.cell.cell import MergedCell
    from openpyxl.utils.cell import get_column_letter
    from doc_parser.adapters.excel_values import display_cell

    formulas = sheet if formulas is None else formulas
    warnings = [] if warnings is None else warnings
    bounds = bounds or _content_bounds(formulas)
    if not bounds:
        return TablePayload()
    top, left, bottom, right = bounds
    if (bottom - top + 2) * (right - left + 1) > MAX_TABLE_CELLS:
        raise ParserError('TOO_LARGE', 'Expanded worksheet exceeds cell budget')
    merges = {(m.min_row, m.min_col): m for m in sheet.merged_cells.ranges}
    headers = [TableCell(text=get_column_letter(col), row=0, col=col-left) for col in range(left, right+1)]
    body = []
    merged_cells = []
    covered = set()
    for r in range(top, bottom + 1):
        cells = []
        for c in range(left, right + 1):
            original = formulas._cells.get((r, c))
            cached = sheet._cells.get((r, c))
            if (r, c) in covered:
                continue
            text = display_cell(cached, original, warnings) if original and cached and not isinstance(original, MergedCell) else ''
            if cache_needs_review and original and original.data_type == 'f' and cached and cached.value is not None:
                warnings.append(f'xlsx_formula_result_unverified:{sheet.title}!{original.coordinate}')
            cell = TableCell(text=_cell_text(text), row=r-top, col=c-left)
            if original and original.hyperlink and original.hyperlink.target:
                url = original.hyperlink.target
                cell.links = [Link(url=url, kind=classify_url(url))]
            merge = merges.get((r, c))
            if merge and original.value is not None:
                cell.rowspan = merge.max_row - r + 1
                cell.colspan = merge.max_col - c + 1
                merged_cells.append(cell.model_dump())
                covered.update((rr, cc) for rr in range(r, merge.max_row + 1)
                               for cc in range(c, merge.max_col + 1))
            cells.append(cell)
        body.append(cells)
    return TablePayload(headers=headers, rows=body, header_row_count=1, merged_cells=merged_cells)
