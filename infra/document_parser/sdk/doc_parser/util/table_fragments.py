"""Validate that fragment ranges partition every row before using them for export."""


def fragment_problem(table):
    if not table.fragments:
        return None
    if table.header_row_count != 1 or not table.headers or table.merged_cells:
        return 'unsupported_structure'
    if any(cell.rowspan != 1 or cell.colspan != 1 for row in [table.headers, *table.rows] for cell in row):
        return 'unsupported_cell_span'
    end, seen = 0, set()
    for fragment in table.fragments:
        if fragment.fragment_id in seen or not fragment.fragment_id:
            return 'duplicate_fragment'
        seen.add(fragment.fragment_id)
        if fragment.row_start != end or not fragment.row_start < fragment.row_end <= len(table.rows):
            return 'incomplete_rows'
        end = fragment.row_end
    return None if end == len(table.rows) else 'incomplete_rows'
