"""Count localized parsing issues once per source content unit."""
import re
from collections import defaultdict

_MASKED_MONTH = re.compile(
    r'(?:落款|签署|签发|盖章)?(?:日期)?[：:]?(?:19|20)\d{2}年'
    r'(?:[□×?？�]+|[（(【\[]?(?:印章遮挡|月份不清|月份不详)[）)】\]]?)?月\d{1,2}日[。.]?'
)
_PAGE_ISSUES = {
    'pdf_table_numeric_conflict', 'pdf_ocr_layout_review', 'pdf_ocr_low_confidence',
    'pdf_ocr_text_disagreement', 'pdf_ocr_layout_unstructured', 'pdf_native_text_order',
}
_ELEMENT_ISSUES = {
    'image_ocr_layout_review', 'image_ocr_low_confidence', 'table_header_inferred',
    'image_chart_review', 'cross_page_table_review', 'chart_content_missing', 'image_content_missing',
    'table_incomplete',
}
_CELL_ISSUES = {
    'xlsx_formula_result_missing', 'xlsx_formula_result_unverified', 'xlsx_number_format_review', 'xlsx_cell_error',
}
_BODY_ISSUES = {'docx_numbering_review', 'docx_math_review', 'docx_image_review', 'docx_footnote_review'}
_DAMAGED_TEXT = re.compile(r'[\x00-\x08\x0b\x0c\x0e-\x1f\ufffd]')


class PublicationQuality:
    def __init__(self):
        self.units = set()
        self.locations = defaultdict(set)
        self.affected = set()
        self.masked_dates = set()

    def add(self, unit, text, *locations):
        self.units.add(unit)
        for location in locations:
            self.locations[location].add(unit)
        if _MASKED_MONTH.fullmatch(''.join(text.split())):
            self.masked_dates.add(unit)
        elif _DAMAGED_TEXT.search(text):
            self.affected.add(unit)

    def assess(self, reasons):
        affected = self.affected.copy()
        unresolved = set()
        details = {reason.partition(':')[0] for reason in reasons if ':' in reason}
        for reason in reasons:
            kind, sep, value = reason.partition(':')
            if kind == 'GARBLED_TEXT' and (self.affected or self.masked_dates):
                continue
            if not sep and kind.lower() in details:
                continue
            if kind in _PAGE_ISSUES:
                keys = [('page', value.split(':')[0])]
            elif kind in _ELEMENT_ISSUES:
                keys = [('element', key) for key in value.split(':')]
            elif kind in _CELL_ISSUES:
                keys = [('cell', value)]
            elif kind in _BODY_ISSUES:
                keys = [('body', ':'.join(value.split(':')[:2]))]
            else:
                unresolved.add(reason)
                continue
            for key in keys:
                if self.locations.get(key):
                    affected.update(self.locations[key])
                else:
                    unresolved.add(reason)
        # A masked signing month is independently acceptable. Structural problems
        # on the same page still count against all other units they affect.
        affected.difference_update(self.masked_dates)
        return {
            'policy': 'localized-5pct-v1',
            'total_units': len(self.units),
            'affected_units': len(affected),
            'affected_locations': sorted(affected),
            'masked_month_locations': sorted(self.masked_dates),
            'unresolved_reasons': sorted(unresolved),
            'accepted': bool(self.units) and not unresolved and len(affected) * 20 <= len(self.units),
        }


def scan_layout_quality(quality, reasons):
    # Only downgrade localized layout notices on pages with extracted content.
    # Grid reconstruction, missing pages and recognition conflicts remain quality inputs.
    layout = re.compile(r'pdf_ocr_layout_review:([1-9][0-9]*)$|pdf_ocr_layout_unstructured:([1-9][0-9]*):([a-zA-Z0-9_-]+)$')
    advisory = []
    for reason in reasons:
        match = layout.fullmatch(reason)
        if match and match[3] != 'grid' and ('page', match[1] or match[2]) in quality.locations:
            advisory.append(reason)
    summaries = {reason.partition(':')[0].upper() for reason in advisory}
    remaining = [reason for reason in reasons if reason not in advisory and reason not in summaries]
    return quality.assess(remaining) | {'policy': 'localized-5pct-scan-layout-v2',
                                        'layout_notices': advisory}


def document_quality(doc, reasons, *, scan_layout_notices=False):
    from doc_parser.util.content import element_text
    from doc_parser.validator.quality import table_integrity

    quality = PublicationQuality()
    localized_reasons = list(reasons)
    for el in doc.elements:
        if el.type in {'link', 'page_break'} or (el.type == 'image' and el.image.is_decorative):
            continue
        ref = el.source_ref
        locations = [('element', el.id)]
        if el.page_span:
            locations.extend(('page', str(p)) for p in range(el.page_span[0], el.page_span[1] + 1))
        elif el.page:
            locations.append(('page', str(el.page)))
        if ref and ref.block_id:
            locations.append(('body', ':'.join(ref.block_id.split(':')[:2])))
        if el.type != 'table':
            if doc.source.file_type == 'xlsx' and el.type == 'heading':
                continue  # generated sheet title
            text = element_text(el).strip()
            if text or el.type in {'image', 'chart'}:
                quality.add(el.id, text, *locations)
            continue
        if 'TABLE_INCOMPLETE' in reasons and table_integrity(doc.model_copy(update={'elements': [el]})) == 0:
            localized_reasons.append('table_incomplete:' + el.id)
        worksheet = doc.source.file_type == 'xlsx' and ref and ref.cell_ranges
        if worksheet:
            from openpyxl.utils.cell import get_column_letter, range_boundaries
            left, top, _, _ = range_boundaries(ref.cell_ranges[0].cell_range)
        rows = el.table.rows if worksheet else [el.table.headers, *el.table.rows]
        for row_number, row in enumerate(rows):
            for cell in row:
                text = cell.content_text().strip()
                if not text:
                    continue
                unit = f'{el.id}:row:{row_number}:col:{cell.col}'
                if worksheet:
                    unit = f'{ref.sheet_name}!{get_column_letter(left + cell.col)}{top + row_number}'
                    quality.add(unit, text, *locations, ('cell', unit))
                else:
                    quality.add(unit, text, *locations, ('page', str(cell.page or el.page)))
    if scan_layout_notices and doc.source.file_type == 'pdf':
        return scan_layout_quality(quality, localized_reasons)
    return quality.assess(localized_reasons)
