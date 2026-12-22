"""Conservative Excel display values; unsupported formats remain reviewable."""
from datetime import date, datetime, time, timedelta
from decimal import Decimal, ROUND_HALF_UP, localcontext
import re


def display_cell(cell, original, warnings):
    location = f'{original.parent.title}!{original.coordinate}'
    value = cell.value
    if original.data_type == 'f' and value is None:
        warnings.append(f'xlsx_formula_result_missing:{location}')
        formula = original.value
        return str(getattr(formula, 'text', formula)) + ' [计算结果缺失]'
    if cell.data_type == 'e':
        warnings.append(f'xlsx_cell_error:{location}')
    if value is None:
        return ''
    pattern = original.number_format or 'General'
    if isinstance(value, (datetime, date, time, timedelta)):
        rendered = format_datetime(value, pattern)
    elif isinstance(value, bool) or not isinstance(value, (int, float, Decimal)):
        return str(value)
    else:
        rendered = format_number(value, pattern)
    if rendered is not None:
        return rendered
    warnings.append(f'xlsx_number_format_review:{location}')
    return f'{value} [Excel格式: {pattern}]'


def format_datetime(value, pattern):
    """Render numeric calendar and clock formats without assuming an Excel locale."""
    match = re.fullmatch(
        r'(?:(yyyy|yy|mm|m|dd|d)([-/.])(yyyy|yy|mm|m|dd|d)(?:\2(yyyy|yy|mm|m|dd|d))?)?'
        r'( ?)(?:(hh|h):mm(:ss)?)?', pattern.lower())
    if not match:
        return None
    first, separator, second, third, space, hour, seconds = match.groups()
    parts = []
    if first:
        tokens = (first, second, third) if third else (first, second)
        if not isinstance(value, date) or len({token[0] for token in tokens}) != len(tokens):
            return None
        fields = {'yyyy': value.year, 'yy': value.year % 100, 'm': value.month,
                  'mm': value.month, 'd': value.day, 'dd': value.day}
        parts.append(separator.join(str(fields[t]).zfill(len(t)) for t in tokens))
    if hour:
        if not isinstance(value, (datetime, time)):
            return None
        clock = str(value.hour).zfill(len(hour)) + f':{value.minute:02}'
        parts.append(clock + (f':{value.second:02}' if seconds else ''))
    return space.join(parts) if parts else None


def format_number(value, pattern='General'):
    """Return a supported numeric display, or None for a format needing review."""
    if pattern.lower() == 'general' or pattern == '@':
        return str(value)
    # Deliberately omit sections, conditions, scaling, currencies and locale rules.
    match = re.fullmatch(r'(0+|#,##0)(?:\.(0+))?(%)?', pattern)
    if match and len(pattern) <= 64:
        integer, fraction, percent = match.groups()
        places = len(fraction or '')
        number = Decimal(str(value))
        with localcontext() as ctx:
            ctx.prec = max(32, len(number.as_tuple().digits) + abs(number.adjusted()) + places + 5)
            if percent:
                number *= 100
            number = number.quantize(Decimal(1).scaleb(-places), rounding=ROUND_HALF_UP)
            text = format(abs(number), (',' if ',' in integer else '') + f'.{places}f')
        if ',' not in integer:
            text = text.zfill(len(integer) + (places + 1 if places else 0))
        return ('-' if number < 0 else '') + text + ('%' if percent else '')
    return None
