"""Conservative OMML conversion: unsupported structures require review."""
from __future__ import annotations

from docx.oxml.ns import qn


class UnsupportedMath(ValueError):
    pass


def omml_text(node) -> str:
    return ''.join(t.text or '' for t in node.iter(qn('m:t')))


def omml_to_latex(node) -> str:
    """Preserve common equation structure; never flatten an unknown operator."""
    tag = node.tag
    if tag == qn('m:t'):
        text = node.text or ''
        replacements = {'\\': r'\backslash ', '{': r'\{', '}': r'\}',
                        '%': r'\%', '&': r'\&', '#': r'\#', '$': r'\$',
                        '_': r'\_', '^': r'\hat{}', '−': '-', '×': r'\times ',
                        '÷': r'\div ', '≤': r'\le ', '≥': r'\ge ', '≠': r'\ne '}
        return ''.join(replacements.get(ch, ch) for ch in text)
    if tag in {qn('m:oMath'), qn('m:oMathPara'), qn('m:e'), qn('m:num'), qn('m:den'),
               qn('m:sup'), qn('m:sub'), qn('m:deg')}:
        return ''.join(omml_to_latex(child) for child in node
                       if child.tag != qn('m:oMathParaPr'))
    if tag == qn('m:r'):
        # Run styling is presentation; its text is the math token.
        if any(child.tag not in {qn('m:rPr'), qn('w:rPr'), qn('m:t')} for child in node):
            raise UnsupportedMath('math run content')
        return ''.join(omml_to_latex(child) for child in node if child.tag == qn('m:t'))

    def part(name):
        element = node.find(qn('m:' + name))
        if element is None:
            raise UnsupportedMath('missing ' + name)
        return omml_to_latex(element)

    local = tag.split('}')[-1]
    supported = {
        'f': {'fPr', 'num', 'den'},
        'sSup': {'sSupPr', 'e', 'sup'},
        'sSub': {'sSubPr', 'e', 'sub'},
        'sSubSup': {'sSubSupPr', 'e', 'sub', 'sup'},
        'rad': {'radPr', 'deg', 'e'},
    }
    allowed = supported.get(local)
    if allowed is None or any(child.tag not in {qn('m:' + name) for name in allowed} for child in node):
        raise UnsupportedMath(local)
    if local == 'f':
        fraction_type = node.find('./' + qn('m:fPr') + '/' + qn('m:type'))
        if fraction_type is not None and fraction_type.get(qn('m:val')) not in {'bar', None}:
            raise UnsupportedMath('fraction type')
        return r'\frac{' + part('num') + '}{' + part('den') + '}'
    if local in {'sSup', 'sSub', 'sSubSup'}:
        result = '{' + part('e') + '}'
        if local in {'sSub', 'sSubSup'}:
            result += '_{' + part('sub') + '}'
        if local in {'sSup', 'sSubSup'}:
            result += '^{' + part('sup') + '}'
        return result
    degree = part('deg')
    hidden = node.find('./' + qn('m:radPr') + '/' + qn('m:degHide'))
    if hidden is not None and hidden.get(qn('m:val'), '1') in {'1', 'true', 'on'}:
        degree = ''
    return r'\sqrt' + ('[' + degree + ']' if degree else '') + '{' + part('e') + '}'
