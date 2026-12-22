"""Render complex cells as records with complete column paths and repeated row labels."""
from __future__ import annotations

from doc_parser.errors import ParserError
from doc_parser.schema.document import TablePayload
from doc_parser.util.html_table import cells_to_markdown
from doc_parser.util.linked_text import with_links


def render_table(table: TablePayload, *, records: bool = False) -> str:
    rows = ([table.headers] if table.headers else []) + table.rows
    complex_table = records or table.header_row_count != 1 or bool(table.merged_cells) or any(
        cell.rowspan > 1 or cell.colspan > 1 for row in rows for cell in row
    )
    if not complex_table:
        markdown = cells_to_markdown(table)
        return '\n\n'.join(s for s in (table.caption, markdown) if s)
    grid = {}
    width = 0
    for r, row in enumerate(rows):
        for cell in row:
            if cell.rowspan < 1 or cell.colspan < 1 or cell.col < 0:
                raise ParserError('INVALID_TABLE', 'Invalid cell span or column')
            if len(grid) + cell.rowspan * cell.colspan > 200_000:
                raise ParserError('TOO_LARGE', 'Expanded table exceeds cell budget')
            for rr in range(r, r + cell.rowspan):
                for cc in range(cell.col, cell.col + cell.colspan):
                    if (rr, cc) in grid:
                        raise ParserError('INVALID_TABLE', 'Overlapping table cells require review')
                    grid[rr, cc] = with_links(cell.content_text(), cell.links)
            width = max(width, cell.col + cell.colspan)
    header_count = table.header_row_count if table.headers else 0
    columns = []
    for c in range(width):
        path = []
        for r in range(header_count):
            value = grid.get((r, c), '').strip()
            if value and (not path or path[-1] != value):
                path.append(value)
        columns.append(' / '.join(path) or f'列{c + 1}')
    records = []
    height = max((r for r, _ in grid), default=-1) + 1
    for r in range(header_count, height):
        values = [grid.get((r, c), '') for c in range(width)]
        if not any(values):
            continue
        fields = [name + ': ' + value.replace('\n', ' / ') for name, value in zip(columns, values)]
        records.append((table.caption + '；' if table.caption else '') + '；'.join(fields))
    # A table containing only headers is still meaningful evidence.
    if not records:
        return '\n\n'.join(s for s in (table.caption, '；'.join(columns)) if s)
    return '\n\n'.join(records)
