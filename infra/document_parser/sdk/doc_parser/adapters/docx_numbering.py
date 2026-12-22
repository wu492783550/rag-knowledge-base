"""Word numbering for the standalone SDK, adapted from infra/dify/extensions/word_sources.py."""
import re

_W = '{http://schemas.openxmlformats.org/wordprocessingml/2006/main}'


def _val(element, name, default=None):
    child = element.find(_W + name) if element is not None else None
    return child.get(_W + 'val', default) if child is not None else default


def _format_number(value, fmt):
    # [MS-DOCX] numFmt Extensions lists U+25CB for zero at 100, rather than
    # U+3007 (ideographDigital) or positional 百 (chineseCountingThousand).
    # https://learn.microsoft.com/en-us/openspecs/office_standards/ms-docx/a1bb5809-e361-4e49-8e16-7f1a67da4121
    if fmt == 'chineseCounting' and 100 <= value <= 2147483647:
        return ''.join('○一二三四五六七八九'[int(digit)] for digit in str(value))
    # Verified shared 1..99 repertoire only; these are NOT the same format
    # as chineseCountingThousand above 99 (ECMA-376 ST_NumberFormat).
    if fmt in ('chineseCounting', 'japaneseCounting') and 0 < value < 100:
        result, pending_zero = '', False
        for divisor, unit in [(1000, '千'), (100, '百'), (10, '十'), (1, '')]:
            digit, value = divmod(value, divisor)
            if digit:
                if pending_zero:
                    result += '零'
                result += '一二三四五六七八九'[digit - 1] + unit
                pending_zero = False
            elif result and value:
                pending_zero = True
        return result[1:] if result.startswith('一十') else result
    if fmt == 'decimal':
        return str(value)
    if fmt == 'decimalZero':
        return str(value).zfill(2)
    if fmt in ('upperLetter', 'lowerLetter'):
        if value < 1:
            raise ValueError('unsupported numbering: nonpositive alphabetic number')
        repetitions, digit = divmod(value - 1, 26)
        result = chr(65 + digit) * (repetitions + 1)
        return result if fmt == 'upperLetter' else result.lower()
    if fmt in ('upperRoman', 'lowerRoman') and 0 < value < 4000:
        result = ''
        for amount, symbol in [(1000, 'M'), (900, 'CM'), (500, 'D'), (400, 'CD'),
                               (100, 'C'), (90, 'XC'), (50, 'L'), (40, 'XL'),
                               (10, 'X'), (9, 'IX'), (5, 'V'), (4, 'IV'), (1, 'I')]:
            count, value = divmod(value, amount)
            result += symbol * count
        return result if fmt == 'upperRoman' else result.lower()
    raise ValueError(f'unsupported numbering format: {fmt}')


class _Numbering:
    def __init__(self, root):
        self.abstract = {x.get(_W + 'abstractNumId'): x for x in root.findall(_W + 'abstractNum')}
        self.instances = {x.get(_W + 'numId'): x for x in root.findall(_W + 'num')}
        self.counts = {}

    def style_level(self, num_id, paragraph, styles):
        abstract = self.abstract.get(_val(self.instances.get(num_id), 'abstractNumId'))
        style_id = _val(paragraph.find(_W + 'pPr'), 'pStyle')
        seen = set()
        while style_id and style_id not in seen and abstract is not None:
            seen.add(style_id)
            matches = [int(node.get(_W + 'ilvl')) for node in abstract.findall(_W + 'lvl')
                       if _val(node, 'pStyle') == style_id]
            if len(matches) == 1:
                return matches[0]
            if len(matches) > 1:
                raise ValueError('ambiguous numbering paragraph style level')
            style_id = _val(styles.get(style_id), 'basedOn')
        return 0

    def level(self, num_id, level):
        instance = self.instances.get(num_id)
        abstract_id = _val(instance, 'abstractNumId')
        abstract = self.abstract.get(abstract_id)
        if abstract is None:
            raise ValueError(f'unresolved numbering definition: {num_id}')
        if abstract.find(_W + 'numStyleLink') is not None:
            raise ValueError('unsupported numbering style link')
        base = next((x for x in abstract.findall(_W + 'lvl') if x.get(_W + 'ilvl') == str(level)), None)
        override = next((x for x in instance.findall(_W + 'lvlOverride') if x.get(_W + 'ilvl') == str(level)), None)
        if override is not None and override.find(_W + 'lvl') is not None:
            base = override.find(_W + 'lvl')
        if base is None:
            raise ValueError(f'unresolved numbering level: {num_id}/{level}')
        return base, int(_val(override, 'startOverride', _val(base, 'start', '1'))), abstract_id

    def prefix(self, num_id, level):
        node, start, abstract_id = self.level(num_id, level)
        if node.find(_W + 'lvlPicBulletId') is not None:
            raise ValueError('unsupported numbering picture bullet')
        counters = self.counts.setdefault(num_id, {})
        counters[level] = counters.get(level, start - 1) + 1
        # Default restart is after the immediately preceding (parent) level.
        for deeper in list(counters):
            if deeper > level:
                definition, _, _ = self.level(num_id, deeper)
                restart = int(_val(definition, 'lvlRestart', str(deeper)))
                if restart and level <= restart - 1:
                    del counters[deeper]
        fmt = _val(node, 'numFmt', 'decimal')
        pattern = _val(node, 'lvlText', '')
        if fmt not in ('bullet', 'none'):
            _format_number(counters[level], fmt)  # Validate even a constant pattern.
        def replace(match):
            ancestor = int(match.group(1)) - 1
            if ancestor > level:
                raise ValueError('unsupported numbering forward level reference')
            definition, initial, _ = self.level(num_id, ancestor)
            value = counters.get(ancestor, initial)
            legal = node.find(_W + 'isLgl')
            legal_enabled = legal is not None and legal.get(_W + 'val', '1') not in ('0', 'false', 'off')
            number_format = 'decimal' if legal_enabled else _val(definition, 'numFmt', 'decimal')
            return _format_number(value, number_format)
        if fmt == 'none' and re.search(r'%[1-9]', pattern):
            raise ValueError('unsupported numbering placeholder with none format')
        rendered = re.sub(r'%([1-9])', replace, pattern)
        suffix = _val(node, 'suff', 'tab')
        if suffix not in ('tab', 'space', 'nothing'):
            raise ValueError('unsupported numbering suffix')
        rendered += {'tab': '\t', 'space': ' ', 'nothing': ''}[suffix] if rendered else ''
        return rendered, {'num_id': num_id, 'abstract_num_id': abstract_id, 'level': level,
                          'format': fmt, 'value': counters[level]}


def _paragraph_properties(paragraph, styles):
    direct = paragraph.find(_W + 'pPr')
    style_id = _val(direct, 'pStyle')
    if style_id is None:
        style_id = next((sid for sid, s in styles.items() if s.get(_W + 'default') == '1'), None)
    properties = [direct] if direct is not None else []
    seen = set()
    while style_id:
        if style_id in seen:
            raise ValueError('cyclic paragraph style')
        seen.add(style_id)
        style = styles.get(style_id)
        if style is None:
            break
        props = style.find(_W + 'pPr')
        if props is not None:
            properties.append(props)
        style_id = _val(style, 'basedOn')
    num_id = level = outline = None
    for props in properties:
        num = props.find(_W + 'numPr')
        if num_id is None:
            num_id = _val(num, 'numId')
        if level is None:
            level = _val(num, 'ilvl')
        if outline is None:
            outline = _val(props, 'outlineLvl')
    heading = int(outline) + 1 if outline is not None and int(outline) < 9 else None
    return num_id, int(level) if level is not None else None, heading


class ParagraphNumbering:
    def __init__(self, document):
        from docx.opc.constants import RELATIONSHIP_TYPE as RT
        from lxml import etree
        try:
            root = document.part.part_related_by(RT.NUMBERING).element
        except KeyError:
            root = etree.Element(_W + 'numbering')
        self.numbering = _Numbering(root)
        self.styles = {s.get(_W + 'styleId'): s for s in document.styles.element
                       if s.get(_W + 'type') == 'paragraph'}

    def resolve(self, paragraph, warnings):
        try:
            num_id, level, heading = _paragraph_properties(paragraph._p, self.styles)
            if num_id in (None, '0'):
                return None, None, heading
            if level is None:
                level = self.numbering.style_level(num_id, paragraph._p, self.styles)
            prefix, meta = self.numbering.prefix(num_id, level)
            if meta['format'] == 'bullet' and any(0xe000 <= ord(c) <= 0xf8ff for c in prefix):
                prefix = '- '
            return prefix.replace('\t', ' '), meta, heading
        except (ValueError, TypeError) as exc:
            warnings.append(f'docx_numbering_review:{exc}')
            return None, None, None
