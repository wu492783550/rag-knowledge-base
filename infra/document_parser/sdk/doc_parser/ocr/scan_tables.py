"""Recover closed ruled cells in a scan using PyMuPDF's table geometry and local OCR."""
import re
import tempfile
from decimal import Decimal, ROUND_HALF_UP
from pathlib import Path

import numpy as np
import pymupdf as pdf

from doc_parser.infra.storage import temporary_directory
from doc_parser.ocr.engine import recognize_image
from doc_parser.schema.document import SourceRef, TableCell, TableElement, TablePayload


def _rulings(mask, minimum):
    # Subsample parallel scan lines. Adjacent strokes are snapped by find_tables.
    for y in range(0, len(mask), 2):
        ends = np.flatnonzero(np.diff(mask[y], prepend=False, append=False))
        for start, stop in zip(ends[::2], ends[1::2]):
            if stop - start >= minimum:
                yield int(start), int(stop), y


def _boundaries(page, region, boxes, *, verify_cells=False):
    if region.width * region.height * 4 > 8_000_000:
        return []
    pix = page.get_pixmap(dpi=144, colorspace=pdf.csGRAY, clip=region)
    if pix.width * pix.height > 8_000_000:
        return []
    from PIL import Image, ImageFilter
    image = Image.frombytes("L", (pix.width, pix.height), pix.samples)
    dark = np.asarray(image.filter(ImageFilter.MinFilter(3))) < 175
    # Longer strokes separate rules from underlines and dense printed glyphs.
    # Retain short rules for small tables.
    horizontal = list(_rulings(dark, max(55, pix.width // 14) if verify_cells else 55))
    vertical = list(_rulings(dark.T, max(35, pix.height // 22) if verify_cells else 35))
    if min(len(horizontal), len(vertical)) < 3 or len(horizontal) + len(vertical) > 1800:
        return []
    lines = [((x/2, y/2), (end/2, y/2)) for x, end, y in horizontal]
    lines.extend(((x/2, y/2), (x/2, end/2)) for y, end, x in vertical)
    with pdf.open() as proxy:
        layout = proxy.new_page(width=pix.width/2, height=pix.height/2)
        # The detector filters empty shapes. Mark real OCR positions in the
        # temporary layout; all returned text comes from the source image.
        for box in boxes.values():
            layout.insert_text(((box.x0+box.x1)/2-region.x0, (box.y0+box.y1)/2-region.y0), 'x', fontsize=2)
        tolerance = 3 if verify_cells else 2
        tables = layout.find_tables(paths=[], add_lines=lines, snap_tolerance=tolerance, join_tolerance=tolerance)
        shift = (region.x0, region.y0, region.x0, region.y0)
        return [[pdf.Rect(cell)+shift for cell in table.cells] for table in tables.tables
                if 2 <= table.row_count <= 80 and 2 <= table.col_count <= 30 and len(table.cells) <= 400]


def _read(page, rect, path, options, *, words=False):
    pix = page.get_pixmap(dpi=options.ocr_dpi, colorspace=pdf.csGRAY, clip=rect)
    pix.save(path)
    return recognize_image(str(path), options, words=words)


def _number(text):
    value = ''.join(text.split())
    if not re.fullmatch(r'[+-]?(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?', value) or len(value) > 18:
        return None
    return Decimal(value.replace(',', ''))


def _audit_totals(page, table, path, options):
    rows = table.rows[table.header_row_count-1:]
    if len(rows) < 3 or rows[-1][0].text.strip().casefold() not in {'total', '合计', '总计'}:
        return False
    if any(row[0].text.strip().casefold() in {'subtotal', '小计', '合计', '总计', 'total'} for row in rows[:-1]):
        return False
    # Limit to additive columns with explicit units, one terminal total and
    # ordinary detail rows. Exclude rates, unit prices, IDs and mixed units.
    affected = []
    for header in table.headers:
        label = re.sub(r'\s+', '', header.text.casefold())
        if not re.fullmatch(r'(?:amount|金额|数量|重量|质量)[（(](?:usd|cny|元|万元|件|kg|千克)[)）]', label):
            continue
        cells = [next((c for c in row if c.col == header.col), None) for row in rows]
        if any(c is None or c.colspan != 1 or c.rowspan != 1 for c in cells):
            continue
        values = [_number(c.text) for c in cells]
        if None in values:
            continue
        quantum = Decimal(1).scaleb(values[-1].as_tuple().exponent)
        if sum(values[:-1]).quantize(quantum, rounding=ROUND_HALF_UP) != values[-1]:
            affected.extend([header, *cells])
    for cell in affected[:12]:
        rect = pdf.Rect(cell.bbox) + (1, 1, -1, -1)
        if not rect.is_empty:
            cell.reread = _read(page, rect, path, options).text.strip()
    return bool(affected)


def audit_detail_totals(table, reread):
    """Check explicitly additive, single-unit columns of a regular detail table."""
    rows = table.rows[table.header_row_count - 1:]
    total_labels = {'total', 'grand total', '合计', '总计'}
    if len(rows) < 2 or not all(row and row[0].col == 0 for row in rows):
        return False
    labels = [row[0].text.strip().casefold() for row in rows]
    if labels[-1] not in total_labels or any(not label or label in total_labels | {'subtotal', '小计'}
                                             for label in labels[:-1]):
        return False
    columns = []
    for header in [c for row in [table.headers, *table.rows[:table.header_row_count-1]] for c in row]:
        label = re.sub(r'\s+', '', header.text.casefold()).replace('（', '(').replace('）', ')')
        if not re.fullmatch(r'(?:amount|金额)\((?:usd|cny|元|万元)\)|(?:quantity|数量)\((?:件|个)\)|'
                            r'(?:weight|重量|质量)\((?:kg|千克)\)|count', label) or header.colspan != 1:
            continue
        cells = [next((c for c in row if c.col == header.col), None) for row in rows]
        if any(c is None or not c.bbox or max(c.colspan, c.rowspan) > 1 for c in cells):
            continue
        # Internal whitespace can separate multiple amounts in a single OCR cell.
        values = [None if re.search(r'\s', c.text.strip()) else _number(c.text) for c in cells]
        if any(v is None for v in values):
            continue
        quantum = Decimal(1).scaleb(values[-1].as_tuple().exponent)
        if sum(values[:-1]).quantize(quantum, rounding=ROUND_HALF_UP) != values[-1]:
            columns.append((header, cells, values, values[-1] - sum(values[:-1])))
    targets = {}
    for header, cells, values, difference in columns:
        # A unique offsetting swap pinpoints a suspect detail row across two columns.
        suspects = {i for other, _, adjacent, delta in columns if abs(other.col-header.col) == 1
                    and delta == -difference for i, value in enumerate(values[:-1])
                    if adjacent[i] - value == difference}
        selected = [cells[suspects.pop()]] if len(suspects) == 1 else cells
        for cell in [header, *selected]:
            targets[cell.row, cell.col] = cell
    for cell in list(targets.values())[:12]:
        cell.reread = reread(cell)
    return bool(columns)


def scan_region_tables(page, region, boxes, lines, options, prefix):
    tables, consumed, issues = [], set(), []
    for index, grid in enumerate(_boundaries(page, region, boxes, verify_cells=options.verify_table_cells)):
        xs = sorted({edge for r in grid for edge in (r.x0, r.x1)})
        ys = sorted({edge for r in grid for edge in (r.y0, r.y1)})
        if len(xs) * len(ys) > 1000:
            continue
        crop = pdf.Rect(xs[0], ys[0], xs[-1], ys[-1]) & region
        inside = {i for i, b in boxes.items() if crop.contains(b)}
        if not inside or crop.is_empty:
            continue
        with tempfile.TemporaryDirectory(dir=temporary_directory(), prefix='grid_ocr_') as folder:
            path = Path(folder) / 'region.png'
            result = _read(page, crop, path, options, words=True)
            scale = 72/options.ocr_dpi
            values = [[] for _ in grid]
            ambiguous = set()
            for line in result.lines:
                if not line.bbox:
                    continue
                box = pdf.Rect(line.bbox)*pdf.Matrix(scale, scale) + (crop.x0,crop.y0,crop.x0,crop.y0)
                hits = [i for i, cell in enumerate(grid) if (cell & box).get_area() > .05*box.get_area()]
                if len(hits) == 1 and (grid[hits[0]] & box).get_area() >= .9*box.get_area():
                    values[hits[0]].append(line.text)
                else:
                    ambiguous.update(hits)
            if len(ambiguous) > 12 and not options.verify_table_cells:
                continue
            # For dense scans keep unassigned text in the page transcript.
            # Bound repeated OCR to a few cells where a local read is meaningful.
            reread_cells = ambiguous if len(ambiguous) <= 12 else set()
            rows = [[] for _ in ys[:-1]]
            for i, rect in enumerate(grid):
                row, col = ys.index(rect.y0), xs.index(rect.x0)
                original = ' '.join(values[i]).strip()
                cell = TableCell(text=original, row=row, col=col, page=page.number+1, bbox=list(rect),
                                 rowspan=ys.index(rect.y1)-row, colspan=xs.index(rect.x1)-col)
                if i in reread_cells:
                    inner = rect + (1,1,-1,-1)
                    if not inner.is_empty:
                        cell.reread = _read(page, inner, path, options).text.strip()
                        if not original and not options.verify_table_cells:
                            cell.text = cell.reread
                rows[row].append(cell)
            if any(not row for row in rows) or not any(c.text for c in rows[0]):
                continue
            for row in rows:
                row.sort(key=lambda c:c.col)
            headers = max(c.rowspan for c in rows[0])
            if headers >= len(rows):
                continue
            for row in rows:
                for cell in row:
                    cell.is_header = cell.row < headers
            table = TablePayload(headers=rows[0], rows=rows[1:], header_row_count=headers, inferred_header=True,
                                 merged_cells=[c.model_dump() for row in rows for c in row if max(c.rowspan,c.colspan)>1])
            def reread(cell):
                rect = pdf.Rect(cell.bbox) + (1, 1, -1, -1)
                if rect.is_empty:
                    return ''
                return _read(page, rect, path, options, words=True).text.strip()

            conflict = (audit_detail_totals(table, reread) if options.verify_table_cells
                        else _audit_totals(page, table, path, options))
            if conflict:
                issues.append(f'pdf_table_numeric_conflict:{page.number+1}')
            ident = f'{prefix}-t{index}'
            tables.append(TableElement(id=ident, page=page.number+1, bbox=list(crop), table=table,
                                       source_ref=SourceRef(adapter='pdf_ocr', block_id=ident)))
            # Empty or mixed cell reads can require comparison to the original
            # line transcript. Preserve those lines and block automatic indexing.
            cell_text = "".join("".join(c.text.split()) for row in rows for c in row)
            if not ambiguous:
                consumed.update(i for i in inside if "".join(lines[i].text.split()) in cell_text)
            issues.append(f'pdf_ocr_layout_unstructured:{page.number+1}:grid')
    return tables, consumed, issues

