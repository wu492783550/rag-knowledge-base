"""Read complete category-chart data from OOXML caches or local workbook cells."""
from decimal import Decimal, InvalidOperation
from xml.etree import ElementTree as ET

from doc_parser.adapters.excel_values import display_cell, format_number
from doc_parser.schema.document import ChartData, CellRangeRef

NS = {'c': 'http://schemas.openxmlformats.org/drawingml/2006/chart',
      'a': 'http://schemas.openxmlformats.org/drawingml/2006/main'}
SUPPORTED = {'barChart', 'lineChart', 'areaChart', 'pieChart', 'doughnutChart'}
MAX_POINTS = 100_000


def _numeric(value, pattern):
    number = Decimal(str(value))
    if not number.is_finite():
        raise ValueError('Non-finite chart value')
    text = format_number(number, pattern)
    if text is None:
        raise ValueError('Unsupported chart number format')
    return text


def _points(cache, numeric, pattern):
    if cache is None:
        raise ValueError('Missing chart cache')
    count = cache.find('c:ptCount', NS)
    size = int(count.get('val')) if count is not None else 0
    points = cache.findall('c:pt', NS)
    if not 0 < size <= MAX_POINTS or len(points) != size:
        raise ValueError('Incomplete chart cache')
    values = {}
    for point in points:
        index = int(point.get('idx'))
        value = point.findtext('c:v', default='', namespaces=NS)
        if index in values or not 0 <= index < size or not value.strip():
            raise ValueError('Incomplete or duplicate chart point')
        values[index] = _numeric(value, pattern) if numeric else value
    return [values[i] for i in range(size)]


def _source(node, resolver=None, numeric=False, pattern=None):
    if node is None:
        raise ValueError('Missing chart series data')
    direct = node.find('c:v', NS)
    if direct is not None and direct.text:
        return [_numeric(direct.text, pattern or 'General') if numeric else direct.text]
    for kind in ('strRef', 'numRef', 'strLit', 'numLit'):
        source = node.find('c:' + kind, NS)
        if source is None:
            continue
        reference = source.findtext('c:f', namespaces=NS)
        if resolver is not None and reference:
            return resolver(reference, numeric, pattern)
        cache = source if kind.endswith('Lit') else source.find('c:' + ('numCache' if kind == 'numRef' else 'strCache'), NS)
        fmt = pattern or (cache.findtext('c:formatCode', namespaces=NS) if cache is not None else None) or 'General'
        formatted_categories = not numeric and kind in {'numRef', 'numLit'} and fmt.lower() != 'general'
        return _points(cache, numeric or formatted_categories, fmt)
    raise ValueError('Unsupported chart source, including multilevel categories')


def _title(node, resolver):
    if node is None:
        return ''
    paragraphs = node.findall('.//a:p', NS)
    if paragraphs:
        return ' / '.join(''.join(p.itertext()).strip() for p in paragraphs).strip()
    text = node.find('c:tx', NS)
    return ' / '.join(_source(text, resolver)) if text is not None else ''


def _scatter_data(group, plot, title, resolver):
    axes = plot.findall('c:valAx', NS)
    if len(axes) != 2 or any(axis.find('c:dispUnits', NS) is not None for axis in axes):
        return None
    chart_axes = [axis.get('val') for axis in group.findall('c:axId', NS)]
    axis_titles = {}
    for axis in axes:
        axis_id = axis.find('c:axId', NS)
        if axis_id is not None:
            axis_titles[axis_id.get('val')] = _title(axis.find('c:title', NS), resolver)
    if len(chart_axes) != 2 or any(axis not in axis_titles for axis in chart_axes):
        return None
    rows = []
    for series in group.findall('c:ser', NS):
        names = _source(series.find('c:tx', NS), resolver)
        xs = _source(series.find('c:xVal', NS), resolver, numeric=True)
        ys = _source(series.find('c:yVal', NS), resolver, numeric=True)
        if len(names) != 1 or not xs or len(xs) != len(ys) or len(rows) + len(xs) > MAX_POINTS:
            return None
        rows.extend([names[0], x, y] for x, y in zip(xs, ys))
    return ChartData(headers=[title or '系列', axis_titles[chart_axes[0]] or 'X', axis_titles[chart_axes[1]] or 'Y'],
                     rows=rows) if rows else None


def category_chart_data(xml, resolver=None, *, allow_scatter=False):
    """Return all aligned series, or None so the caller retains the review gate."""
    try:
        root = ET.fromstring(xml)
        plot = root.find('c:chart/c:plotArea', NS)
        if plot is None:
            return None
        groups = [child for child in plot if child.tag.rsplit('}', 1)[-1].endswith('Chart')]
        if len(groups) != 1:
            return None
        kind = groups[0].tag.rsplit('}', 1)[-1]
        title = _title(root.find('c:chart/c:title', NS), resolver)
        if kind == 'scatterChart' and allow_scatter:
            return _scatter_data(groups[0], plot, title, resolver)
        if kind not in SUPPORTED:
            return None
        if plot.find('c:valAx/c:dispUnits', NS) is not None:
            return None
        if resolver is None and plot.find('c:dateAx', NS) is not None:
            return None
        grouping = groups[0].find('c:grouping', NS)
        if grouping is not None and grouping.get('val') == 'percentStacked':
            return None
        category_axis = plot.find('c:catAx/c:title', NS)
        if category_axis is None:
            category_axis = plot.find('c:dateAx/c:title', NS)
        category_title = _title(category_axis, resolver) or '分类'
        value_title = _title(plot.find('c:valAx/c:title', NS), resolver)
        axis_format = plot.find('c:valAx/c:numFmt', NS)
        # Tick label precision does not define observation precision.
        if axis_format is not None and axis_format.get('formatCode', 'General').lower() != 'general':
            value_title = ' / '.join(s for s in (value_title, '轴刻度格式: ' + axis_format.get('formatCode', '')) if s)
        labels, columns, headers = None, [], [' / '.join(s for s in (title, category_title) if s)]
        for series in groups[0].findall('c:ser', NS):
            names = _source(series.find('c:tx', NS), resolver)
            if len(names) != 1 or not names[0].strip():
                raise ValueError('Missing series name')
            categories = _source(series.find('c:cat', NS), resolver)
            values = _source(series.find('c:val', NS), resolver, numeric=True)
            if not categories or len(categories) != len(values) or (labels is not None and labels != categories):
                raise ValueError('Misaligned chart categories/series')
            if len(categories) * (len(columns) + 1) > MAX_POINTS:
                raise ValueError('Chart exceeds point budget')
            labels = categories
            headers.append(' / '.join(s for s in (names[0], value_title) if s))
            columns.append(values)
        if not columns:
            return None
        return ChartData(headers=headers, rows=[[label, *(column[i] for column in columns)] for i, label in enumerate(labels)])
    except (ValueError, TypeError, KeyError, InvalidOperation, ET.ParseError):
        return None


def xlsx_chart_data(chart, workbook, formulas, include_hidden=False, *, source_ranges=None):
    from openpyxl.utils.cell import range_to_tuple, get_column_letter
    from openpyxl.xml.functions import tostring
    locations = []

    def resolve(reference, numeric, pattern):
        if '[' in reference or ']' in reference:
            raise ValueError('External chart reference')
        sheet_name, bounds = range_to_tuple(reference)
        sheet_name = sheet_name.replace("''", "'")
        sheet = workbook[sheet_name]
        if sheet.sheet_state != 'visible' and not include_hidden:
            raise ValueError('Hidden chart source')
        min_col, min_row, max_col, max_row = bounds
        if min_col != max_col and min_row != max_row:
            raise ValueError('Chart range must be one dimensional')
        if not min_col or not min_row or not max_col or not max_row or (max_col-min_col+1)*(max_row-min_row+1) > MAX_POINTS:
            raise ValueError('Invalid chart range')
        values = []
        for row in sheet.iter_rows(min_row=min_row, max_row=max_row, min_col=min_col, max_col=max_col):
            for cell in row:
                warnings = []
                text = display_cell(cell, formulas[sheet_name][cell.coordinate], warnings)
                if warnings or not text.strip():
                    raise ValueError('Incomplete chart source cell')
                if numeric:
                    _numeric(cell.value, 'General')
                values.append(_numeric(cell.value, pattern) if numeric and pattern else text)
        first = f'{get_column_letter(min_col)}{min_row}'
        last = f'{get_column_letter(max_col)}{max_row}'
        location = CellRangeRef(sheet_name=sheet_name, cell_range=first if first == last else f'{first}:{last}')
        if location not in locations:
            locations.append(location)
        return values

    data = category_chart_data(tostring(chart._write()), resolve)
    if data is not None and source_ranges is not None:
        source_ranges.extend(locations)
    return data
