import re
from types import SimpleNamespace

from doc_parser.ocr.pdf_tables import match_table_lines
from doc_parser.schema.document import ParagraphElement, SourceRef
from doc_parser.util.text import clean_text
from doc_parser.validator.pdf_pages import _normalized


def _repair_numbered_code(element, native_lines, box):
    model_lines = []
    for line in element.code.text.splitlines():
        match = re.fullmatch(r'\s*(\d{1,5})\s+(\S.*)', line)
        if match:
            model_lines.append((int(match[1]), match[2]))
        elif model_lines and line.strip():
            number, previous = model_lines[-1]
            model_lines[-1] = (number, previous + line.strip())
    if len(model_lines) < 2 or [number for number, _ in model_lines] != list(range(1, len(model_lines) + 1)):
        return []
    search = box + (-4, -2, 4, 2)
    enclosed = [(text, line_box) for text, line_box in native_lines
                if line_box.get_area() and (line_box & search).get_area() >= line_box.get_area() * .75]
    if len(enclosed) != 2 * len(model_lines):
        return []
    split = sorted(enclosed, key=lambda item: item[1].x0)
    gutter = sorted(split[:len(model_lines)], key=lambda item: item[1].y0)
    body = sorted(split[len(model_lines):], key=lambda item: item[1].y0)
    if max(line_box.x1 for _, line_box in gutter) + 3 > min(line_box.x0 for _, line_box in body):
        return []
    matches = []
    for (number, model), (marker, marker_box), (text, text_box) in zip(model_lines, gutter, body):
        if marker.strip() != str(number) or abs(marker_box.y0 - text_box.y0) > 2 or '\ufffd' in text:
            return []
        matches.append(_normalized(model) == _normalized(text))
    if not (matches[0] and matches[-1]) or sum(matches) / len(matches) < .8:
        return []
    element.code.text = '\n'.join(text.rstrip() for text, _ in body)
    element.source_ref = SourceRef(adapter='pdf_native_text', block_id=f'page:{element.page}:code:{body[0][1].y0:.3f}')
    return [[_normalized(text), list(line_box)] for text, line_box in gutter]


def _bind_ruled_cells(page, box, payload):
    """Bind the model's cells only when the clipped vector grid agrees on every cell."""
    grids = page.find_tables(clip=box + (-3, -3, 3, 3)).tables
    if len(grids) != 1:
        return False
    grid = grids[0]
    rows = [payload.headers, *payload.rows]
    if grid.row_count != len(rows):
        return False
    extracted = grid.extract()
    xs = sorted({x for cell in grid.cells for x in (cell[0], cell[2])})
    ys = sorted({y for cell in grid.cells for y in (cell[1], cell[3])})
    positions = []
    for r, row in enumerate(rows):
        for cell in row:
            if cell.col < 0 or cell.col >= grid.col_count:
                return False
            rect = grid.rows[r].cells[cell.col]
            if rect is None or _normalized(extracted[r][cell.col] or '') != _normalized(cell.text):
                return False
            if (xs.index(rect[2]) - xs.index(rect[0]), ys.index(rect[3]) - ys.index(rect[1])) != (cell.colspan, cell.rowspan):
                return False
            positions.append((cell, rect, r))
    if len(positions) != len(grid.cells):
        return False
    for cell, rect, r in positions:
        cell.bbox = list(rect)
        cell.page = page.number + 1
        cell.is_header = r < payload.header_row_count
    return True


def supplement_native_text(raw, path, *, continuous_tables=False, verify_table_cells=False):
    import pymupdf

    if not any(element.page and element.bbox for element in raw.elements):
        return raw
    used_ids = {element.id for element in raw.elements}
    with pymupdf.open(path) as pdf:
        for number, page in enumerate(pdf, 1):
            positioned = [(element, pymupdf.Rect(element.bbox)) for element in raw.elements
                          if element.page == number and element.bbox]
            if not positioned:
                continue
            blocks = page.get_text('dict', flags=pymupdf.TEXTFLAGS_TEXT, sort=True)['blocks']
            native_lines = [(''.join(span['text'] for span in line['spans']), pymupdf.Rect(line['bbox']))
                            for block in blocks for line in block.get('lines', ()) if line['dir'] == (1.0, 0.0)]
            verified_captions = []
            for element, box in positioned:
                if continuous_tables and element.type == 'table':
                    if verify_table_cells and native_lines and _bind_ruled_cells(page, box, element.table):
                        from doc_parser.ocr.scan_tables import audit_detail_totals
                        if audit_detail_totals(element.table, lambda c: page.get_textbox(pymupdf.Rect(c.bbox)).strip()):
                            raw.extra.setdefault('enhancer_warnings', []).append(f'pdf_table_numeric_conflict:{number}')
                    expanded = box + (-2, -2, 2, 2)
                    inside = [(index, SimpleNamespace(text=text), line_box)
                              for index, (text, line_box) in enumerate(native_lines)
                              if _normalized(text) and line_box.get_area()
                              and (line_box & expanded).get_area() >= .9 * line_box.get_area()]
                    if match_table_lines(element.table, inside):
                        element.table.header_confirmed = True
                        raw.extra.setdefault('pdf_native_verified_tables', []).append(element.id)
                        if element.table.caption:
                            verified_captions.append((_normalized(element.table.caption), box))
                if element.type == 'code':
                    gutters = _repair_numbered_code(element, native_lines, box)
                    if gutters:
                        raw.extra.setdefault('pdf_code_gutters', {}).setdefault(str(number), []).extend(gutters)
            text_boxes = [box + (-2, -2, 2, 2) for element, box in positioned
                          if element.type not in {'image', 'page_break', 'link'}]
            for block in blocks:
                lines = [(''.join(span['text'] for span in line['spans']), pymupdf.Rect(line['bbox']))
                         for line in block.get('lines', ()) if line['dir'] == (1.0, 0.0)]
                if not lines or len(lines) != len(block['lines']):
                    continue
                lines = [(text, box) for text, box in lines if _normalized(text) and box.get_area()]
                if not lines or any(
                    (box & existing).get_area() >= box.get_area() * .5
                    for _, box in lines for existing in text_boxes
                ):
                    continue
                text = clean_text('\n'.join(line for line, _ in lines))
                if '\ufffd' in text or not any(char.isalnum() for char in text):
                    continue
                box = pymupdf.Rect(block['bbox'])
                if any(_normalized(text) == caption and 0 <= table.y0 - box.y1 <= box.height
                       and abs(table.x0 - box.x0) <= box.height and box.x1 <= table.x1
                       for caption, table in verified_captions):
                    continue
                block_id = f'page:{number}:block:{block["number"]}'
                element_id = f'native-{number}-{block["number"]}'
                while element_id in used_ids:
                    element_id += '-text'
                used_ids.add(element_id)
                following = next((element for element, other in positioned if other.y0 > box.y1), None)
                if following is None:
                    index = next((index for index, element in enumerate(raw.elements)
                                  if element.page and element.page > number), len(raw.elements))
                else:
                    index = raw.elements.index(following)
                previous = next((element for element in reversed(raw.elements[:index]) if element.page == number), None)
                raw.elements.insert(index, ParagraphElement(
                    id=element_id, text=text, page=number, bbox=list(box),
                    path=list(previous.path if previous else []),
                    source_ref=SourceRef(adapter='pdf_native_text', block_id=block_id),
                ))
    return raw
