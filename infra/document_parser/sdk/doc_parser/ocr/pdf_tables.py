import re
from statistics import median

from doc_parser.validator.pdf_pages import _normalized


def _cell_key(text):
    return re.sub(r'\W+', '', _normalized(text)).casefold()


def _row_keys(row):
    return {_cell_key(cell.content_text()) for cell in row} - {''}


def _line_bands(lines):
    groups = []
    for index, line, box in sorted(lines, key=lambda item: (item[2].y0 + item[2].y1) / 2):
        center = (box.y0 + box.y1) / 2
        if not groups or center - groups[-1][0] > box.height * .6:
            groups.append((center, []))
        groups[-1][1].append((index, _cell_key(line.text), box))
    return [band for _, band in groups]


def locate_table_crop(table, lines, table_box):
    if not table.inferred_header or len(_row_keys(table.headers)) > 1:
        return None
    if not lines:
        return None
    line_height = median(box.height for _, _, box in lines)
    bands = _line_bands(lines)
    candidates = []
    for row_index, row in enumerate(table.rows):
        keys = _row_keys(row)
        if len(keys) < 3:
            continue
        for band_index, band in enumerate(bands):
            anchors = [key for _, key, _ in sorted(band, key=lambda item: item[2].x0) if key in keys]
            if len(set(anchors)) < 3:
                continue
            body = []
            next_band = band_index + 1
            for data_row in table.rows[row_index + 1:]:
                values = _row_keys(data_row)
                match = None
                for index in range(next_band, len(bands)):
                    data_band = bands[index]
                    previous_band = body[-1][0] if body else band
                    if data_band[0][2].y0 - previous_band[0][2].y0 > 7 * line_height:
                        break
                    hits = {key for _, key, _ in data_band if len(key) >= 3 and
                            any(key in value for value in values)}
                    if len(hits) >= 2:
                        match = (index, hits)
                        break
                if match is None:
                    break
                matched_index, anchors_in_row = match
                body.append((bands[matched_index], anchors_in_row))
                next_band = matched_index + 1
            if len(body) < 2:
                continue
            left = min(box.x0 for _, _, box in band + [line for group, _ in body for line in group])
            top = min(box.y0 for _, _, box in band)
            bottom = max(box.y1 for _, _, box in body[-1][0])
            crop = type(table_box)(left - line_height, top - line_height * .5,
                                   table_box.x1, bottom + line_height * 1.5) & table_box
            if 0 < crop.get_area() < .75 * table_box.get_area():
                candidates.append((crop, anchors, [keys for _, keys in body]))
    return candidates[0] if len(candidates) == 1 else None


def crop_matches_evidence(table, anchors, row_anchors):
    header = [_cell_key(cell.content_text()) for cell in table.headers]
    if [key for key in header if key in anchors] != anchors or len(table.rows) != len(row_anchors):
        return False
    return all(all(any(key in value for value in _row_keys(row)) for key in expected)
               for row, expected in zip(table.rows, row_anchors))


def match_table_lines(table, lines):
    if table.header_row_count != 1 or not table.rows or table.merged_cells:
        return set()
    rows = [table.headers, *table.rows]
    anchors, consumed = {}, set()
    last_bottom = None
    for row_index, row in enumerate(rows):
        populated = [cell for cell in row if cell.content_text().strip()]
        if len(populated) < 2 or len(row) != len(table.headers):
            return set()
        previous_box = None
        boxes = []
        for cell in populated:
            text = _normalized(cell.content_text())
            matches = [(index, box) for index, line, box in lines if index not in consumed
                       and _normalized(line.text) == text
                       and (last_bottom is None or box.y0 >= last_bottom)
                       and (previous_box is None or (box.x0 >= previous_box.x1
                            and min(box.y1, previous_box.y1) > max(box.y0, previous_box.y0)))
                       and (row_index == 0 or (cell.col in anchors
                            and abs(box.x0 - anchors[cell.col]) <= box.height))]
            if not matches:
                return set()
            index, box = min(matches, key=lambda match: (match[1].y0, match[1].x0))
            consumed.add(index)
            boxes.append(box)
            previous_box = box
            if row_index == 0:
                anchors[cell.col] = box.x0
        last_bottom = max(box.y1 for box in boxes)
    return consumed if consumed == {index for index, _, _ in lines} else set()
