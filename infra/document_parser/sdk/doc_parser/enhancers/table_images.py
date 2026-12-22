"""Write recognized image content into its native table cell without replacing text."""
from doc_parser.util.table_images import locate_cell, recognized_image_text


class TableImageEnhancer:
    name = 'table_images'

    def enabled(self, precheck, options):
        return True

    def apply(self, doc, ctx=None):
        tables = {el.id: el.table for el in doc.elements if el.type == 'table'}
        for el in doc.elements:
            if el.type != 'image' or el.image.table_cell is None:
                continue
            location = el.image.table_cell
            table = tables.get(location.table_id)
            cell = locate_cell(table, location.row, location.col) if table is not None else None
            text = recognized_image_text(el.image)
            if cell is None:
                doc.extra.setdefault('enhancer_warnings', []).append(f'table_image_review:{el.id}:unresolved_cell')
                continue
            if text:
                cell.image_texts[el.id] = text
                table.markdown = None
                el.image.text_in_elements = True
            else:
                cell.image_texts.pop(el.id, None)
                el.image.text_in_elements = False
        return doc
