"""Shared cell lookup and text composition for images with native cell anchors."""


def locate_cell(table, row, col):
    rows = ([table.headers] if table.headers else []) + table.rows
    matches = [cell for r, cells in enumerate(rows) for cell in cells
               if r <= row < r + cell.rowspan and cell.col <= col < cell.col + cell.colspan]
    return matches[0] if len(matches) == 1 else None


def recognized_image_text(image):
    description = image.vlm_description if image.vlm_verified else None
    return '\n'.join(dict.fromkeys(text.strip() for text in (image.ocr_text, description)
                                  if text and text.strip() and text.strip() != 'suspected_chart'))


def bound_image_text_present(element, tables):
    location = element.image.table_cell
    table = tables.get(location.table_id) if location else None
    cell = locate_cell(table, location.row, location.col) if table is not None else None
    expected = recognized_image_text(element.image)
    return bool(expected and cell is not None and cell.image_texts.get(element.id) == expected)
