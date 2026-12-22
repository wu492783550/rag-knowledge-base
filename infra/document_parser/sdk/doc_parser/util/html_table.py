from __future__ import annotations

from html.parser import HTMLParser

from doc_parser.schema.document import TableCell, TablePayload
from doc_parser.util.linked_text import with_links


class _TableParser(HTMLParser):
    """Read sparse cells retaining spans and multiple header rows."""

    def __init__(self):
        super().__init__()
        self.rows = []
        self.header_rows = 0
        self._row = None
        self._cell = None
        self._parts = []
        self._occupied = set()
        self._depth = 0
        self._thead = False
        self._header = False
        self._column = 0

    def handle_starttag(self, tag, attrs):
        if tag == 'table':
            self._depth += 1
            if self._depth > 1:
                raise ValueError('nested_table_requires_review')
        elif tag == 'thead':
            self._thead = True
        elif tag == 'tr' and self._depth:
            self._row, self._column, self._header = [], 0, True
        elif tag in {'td', 'th'} and self._row is not None:
            attributes = dict(attrs)
            r = len(self.rows)
            while (r, self._column) in self._occupied:
                self._column += 1
            rowspan = int(attributes.get('rowspan') or 1)
            colspan = int(attributes.get('colspan') or 1)
            if not 1 <= rowspan <= 1000 or not 1 <= colspan <= 1000:
                raise ValueError('invalid_table_span')
            if len(self._occupied) + rowspan * colspan > 200_000:
                raise ValueError('expanded_table_too_large')
            self._cell = TableCell(row=r, col=self._column, rowspan=rowspan, colspan=colspan)
            self._parts = []
            self._header &= self._thead or tag == 'th' and attributes.get('scope') not in {'row', 'rowgroup'}
            for rr in range(r, r + rowspan):
                for cc in range(self._column, self._column + colspan):
                    self._occupied.add((rr, cc))
            self._column += colspan
        elif tag == 'br' and self._cell is not None:
            self._parts.append(chr(10))

    def handle_endtag(self, tag):
        if tag in {'td', 'th'} and self._cell is not None:
            self._cell.text = ''.join(self._parts).strip()
            self._row.append(self._cell)
            self._cell = None
        elif tag == 'tr' and self._row is not None:
            if self._row and self._header and self.header_rows == len(self.rows):
                self.header_rows += 1
            self.rows.append(self._row)
            self._row = None
        elif tag == 'thead':
            self._thead = False
        elif tag == 'table':
            self._depth -= 1

    def handle_data(self, data):
        if self._cell is not None:
            self._parts.append(data)


def html_table_to_payload(html: str, caption: str | None = None) -> TablePayload:
    parser = _TableParser()
    parser.feed(html or '')
    rows = parser.rows
    count = parser.header_rows or (1 if rows else 0)
    return TablePayload(
        caption=caption, headers=rows[0] if rows else [], rows=rows[1:],
        header_row_count=count, inferred_header=not bool(parser.header_rows),
        merged_cells=[c.model_dump() for row in rows for c in row if c.rowspan > 1 or c.colspan > 1],
    )


def escape_cell(text: str) -> str:
    return text.replace('\\', '\\\\').replace('|', '\\|').replace('\r\n', '\n').replace('\n', '<br>')


def cells_to_markdown(payload: TablePayload) -> str:
    width = max([len(payload.headers), *(len(row) for row in payload.rows)], default=0)
    if not width:
        return ''
    headers = [escape_cell(with_links(c.content_text(), c.links)) for c in payload.headers]
    headers += [''] * (width - len(headers))
    lines = ['| ' + ' | '.join(headers) + ' |', '| ' + ' | '.join(['---'] * width) + ' |']
    for row in payload.rows:
        cells = [escape_cell(with_links(c.content_text(), c.links)) for c in row]
        lines.append('| ' + ' | '.join(cells + [''] * (width - len(cells))) + ' |')
    return '\n'.join(lines)
