"""Deterministic PDF continued-table normalisation."""
import re
import unicodedata
from copy import deepcopy

from doc_parser.schema.document import TableFragment


def _key(text):
    return ' '.join(unicodedata.normalize('NFKC', text or '').casefold().split()).strip(' :：-')


def _caption(text):
    text = unicodedata.normalize('NFKC', text or '').strip()
    stripped = re.sub(r'\s*\(\s*(?:continued|cont\.?|续表?)\s*\)\s*$', '', text, flags=re.I)
    stripped = re.sub(r'\s*(?:[-—:]\s*)?\bcontinued\s*$', '', stripped, flags=re.I)
    stripped = re.sub(r'^续表(?=\s*[\d一二三四五六七八九十])', '表', stripped)
    return _key(stripped), stripped != text


def _cell_width(cell):
    return max(1, cell.colspan) + cell.col


def _width(table):
    cells = [cell for row in [table.headers, *table.rows] for cell in row]
    return max([len(table.headers), *(len(row) for row in table.rows),
                *(_cell_width(cell) for cell in cells)], default=0)


def _row_width(row):
    return max([len(row), *(_cell_width(cell) for cell in row)], default=0)


def _row_key(row):
    return tuple(_key(cell.content_text()) for cell in row)


def _header_match(a, b):
    if not a or not b or _row_width(a) != _row_width(b):
        return False
    return _row_key(a) == _row_key(b)


def _same_columns(a, b, geometry):
    if _width(a.table) != _width(b.table):
        return False
    if not a.table.headers or not b.table.headers:
        return True
    if not _header_match(a.table.headers, b.table.headers):
        return False
    for left, right in zip(a.table.headers, b.table.headers, strict=False):
        if not left.bbox or not right.bbox or left.page not in geometry or right.page not in geometry:
            continue
        ga, gb = geometry[left.page], geometry[right.page]
        for index in (0, 2):
            if abs(left.bbox[index] / ga.width_pt - right.bbox[index] / gb.width_pt) > .03:
                return False
    return True


def _edge_match(a, b, geometry):
    last = a.table.fragments[-1] if a.table.fragments else a
    page_a = last.page_span[1] if last.page_span else last.page
    page_b = b.page_span[0] if b.page_span else b.page
    if page_a is None or page_b != page_a + 1 or not last.bbox or not b.bbox:
        return False
    ga, gb = geometry.get(page_a), geometry.get(page_b)
    if ga is None or gb is None or min(ga.width_pt, gb.width_pt, ga.height_pt, gb.height_pt) <= 0:
        return False
    return (last.bbox[3] >= .65 * ga.height_pt and b.bbox[1] <= .35 * gb.height_pt
            and abs(last.bbox[0] / ga.width_pt - b.bbox[0] / gb.width_pt) <= .03
            and abs(last.bbox[2] / ga.width_pt - b.bbox[2] / gb.width_pt) <= .03)


def _compatible_shape(table):
    width = _width(table)
    return width >= 2 and table.rows and all(_row_width(row) <= width for row in table.rows)


def _fragment(table, start=0):
    if table.table.fragments:
        return [part.model_copy(deep=True, update={'row_start': start + part.row_start,
                                                    'row_end': start + part.row_end})
                for part in table.table.fragments]
    return [TableFragment(fragment_id=table.id, page=table.page, page_span=table.page_span,
                          bbox=deepcopy(table.bbox), source_ref=deepcopy(table.source_ref),
                          row_start=start, row_end=start + len(table.table.rows),
                          repeated_headers=[c.model_copy(deep=True) for c in table.table.headers
                                            if start and c.bbox])]


def _drop_repeated_header(previous, current):
    rows = current.table.rows
    if rows and _header_match(previous.table.headers, rows[0]):
        return rows[1:]
    return rows


def _join(previous, current):
    count = len(previous.table.rows)
    rows = _drop_repeated_header(previous, current)
    current_fragments = _fragment(current, count)
    if len(rows) != len(current.table.rows) and current_fragments:
        current_fragments[-1].row_end = count + len(rows)
    fragments = _fragment(previous) + current_fragments
    previous.table.rows.extend(deepcopy(rows))
    for row_index, row in enumerate(previous.table.rows, 1):
        for col, cell in enumerate(row):
            cell.row = row_index
            if cell.col < 0:
                cell.col = col
    previous.table.fragments = fragments
    previous.table.inferred_header |= current.table.inferred_header
    previous.table.header_confirmed = ((not previous.table.inferred_header or previous.table.header_confirmed)
                                       and (not current.table.inferred_header or current.table.header_confirmed))
    previous.table.markdown = None
    previous.page_span = (previous.page_span[0] if previous.page_span else previous.page,
                          current.page_span[1] if current.page_span else current.page)
    previous.bbox = None
    previous.source_ref = None


def apply(raw):
    if not raw.adapter.startswith('pdf_'):
        return raw
    geometry = {page.page: page for page in raw.page_geometry}
    image_tables = {el.image.table_cell.table_id for el in raw.elements
                    if el.type == 'image' and el.image.table_cell is not None}
    output, candidate, parents = [], None, {}
    warnings = raw.extra.setdefault('enhancer_warnings', [])
    for el in raw.elements:
        if el.type != 'table':
            output.append(el)
            if el.type not in {'page_break', 'link', 'aside', 'footnote'}:
                candidate = None
            continue
        previous = output[candidate] if candidate is not None else None
        if previous is None or previous.type != 'table':
            output.append(el)
            candidate = len(output) - 1
            continue
        first_caption, _ = _caption(previous.table.caption)
        next_caption, explicit = _caption(el.table.caption)
        same_caption = bool(first_caption) and first_caption == next_caption
        shape = _compatible_shape(previous.table) and _compatible_shape(el.table)
        columns = _same_columns(previous, el, geometry)
        edge = _edge_match(previous, el, geometry)
        page_a = previous.page_span[1] if previous.page_span else previous.page
        pages_adjacent = page_a is not None and el.page is not None and page_a == el.page - 1
        can_join = (shape and columns and (edge or (pages_adjacent and (explicit or same_caption)))
                    and previous.id not in image_tables and el.id not in image_tables)
        if can_join:
            _join(previous, el)
            parents[el.id] = previous.id
            continue
        if same_caption or explicit or pages_adjacent:
            warning = f'cross_page_table_review:{previous.id}:{el.id}'
            if warning not in warnings:
                warnings.append(warning)
        output.append(el)
        candidate = len(output) - 1
    for el in output:
        if el.parent_id in parents:
            el.parent_id = parents[el.parent_id]
    raw.elements = output
    return raw
