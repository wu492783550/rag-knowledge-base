"""Physical page coverage, with blank-page evidence collected from the source PDF."""
from __future__ import annotations

from collections import Counter
import unicodedata

from doc_parser.util.content import element_text
from doc_parser.util.text import clean_text


def _normalized(text):
    return ''.join(unicodedata.normalize('NFKC', clean_text(text)).split())


def _native_text_issues(page, represented, *, flags, gutters=()):
    lines = []
    gutter_records = {(text, tuple(box)) for text, box in gutters}
    for block in page.get_text('dict', flags=flags)['blocks']:
        for line in block.get('lines', ()):
            text = _normalized(''.join(span['text'] for span in line['spans']))
            if text and (text, tuple(line['bbox'])) not in gutter_records:
                lines.append((text, line['bbox'], line['dir']))
    # Prefer consecutive matches in source stream order. This also disambiguates
    # repeated prose whose identical words wrap at different source positions.
    starts = []
    cursor = 0
    for text, _, _ in lines:
        start = represented.find(text, cursor)
        if start < 0:
            break
        starts.append(start)
        cursor = start + len(text)
    if len(starts) != len(lines):
        # Reordered lines may still all be present. No two source lines may
        # reuse the same output characters as evidence.
        starts = [0] * len(lines)
        occupied = bytearray(len(represented))
        for index in sorted(range(len(lines)), key=lambda index: -len(lines[index][0])):
            text = lines[index][0]
            start = represented.find(text)
            while start >= 0 and any(occupied[start:start + len(text)]):
                start = represented.find(text, start + 1)
            if start < 0:
                return ['pdf_native_text_incomplete']
            occupied[start:start + len(text)] = b'\x01' * len(text)
            starts[index] = start

    # Overlapping rows, separate columns, repeated text and rotated text
    # do not establish vertical precedence.
    counts = Counter(text for text, _, _ in lines)
    placed = [(box, start) for (text, box, direction), start in zip(lines, starts)
              if direction == (1.0, 0.0) and counts[text] == 1 and represented.count(text) == 1]
    placed.sort(key=lambda item: item[0][1])
    starts = [start for _, start in placed]
    if starts == sorted(starts):
        return []
    for index, (upper, start) in enumerate(placed):
        for lower, next_start in placed[index + 1:]:
            if next_start >= start or upper[3] > lower[1]:
                continue
            overlap = min(upper[2], lower[2]) - max(upper[0], lower[0])
            if overlap > 0:
                return ['pdf_native_text_order']
    return []


def _verifiable_text(element):
    if element.type in {'link', 'page_break'}:
        return ''
    if element.type == 'image':
        if element.image.is_decorative:
            return ''
        ocr = '' if element.image.text_in_elements else element.image.ocr_text
        return '\n'.join(part for part in (element.image.caption, ocr) if part)
    return element_text(element)


def inspect_source_pages(raw, path):
    import fitz
    try:
        blank, model_review = [], []
        verified_tables = set(raw.extra.get('pdf_ocr_verified_tables', ()))
        native_tables = set(raw.extra.get('pdf_native_verified_tables', ()))
        with fitz.open(path) as pdf:
            raw.metadata.page_count = len(pdf)
            for number, page in enumerate(pdf, 1):
                native = page.get_text().strip()
                existing = [el for el in raw.elements if el.page == number
                            or el.page_span and el.page_span[0] <= number <= el.page_span[1]]
                represented = _normalized(''.join(_verifiable_text(el) for el in existing))
                native_key = _normalized(native)
                warnings = raw.extra.setdefault('enhancer_warnings', [])
                stale = f'pdf_page_unreadable:{number}:native_text_not_extracted'
                if native_key and native_key in represented and stale in warnings:
                    warnings.remove(stale)
                    warnings.append(f'pdf_native_text_represented:{number}')
                # A native footer is no evidence for model-generated body text.
                # Check each model block even on mixed/vector pages; uncertain
                # transformations require review rather than an inferred match.
                for element in existing:
                    if element.type in {'image', 'link', 'page_break'}:
                        continue
                    if element.type == 'table' and not element.table.fragments and element.id in verified_tables:
                        continue
                    adapter = element.source_ref.adapter if element.source_ref else raw.adapter
                    text = _normalized(element_text(element))
                    if adapter == 'pdf_mineru' and text and (not native_key or text not in native_key):
                        model_review.append(number)
                        break
                if native_key:
                    gutters = raw.extra.get('pdf_code_gutters', {}).get(str(number), ())
                    issues = _native_text_issues(page, represented, flags=fitz.TEXTFLAGS_TEXT, gutters=gutters)
                    for issue in issues:
                        warnings.append(f'{issue}:{number}')
                    if not issues:
                        warnings.extend(f'pdf_native_table_verified:{el.id}' for el in existing
                                        if el.type == 'table' and el.id in native_tables)
                    continue
                # Only an actually white render is exempt. Images, vector marks,
                # annotations and faint content must not count as proven blank.
                pix = page.get_pixmap(dpi=72, colorspace=fitz.csGRAY, alpha=False)
                if pix.samples and min(pix.samples) == 255:
                    blank.append(number)
        raw.extra['pdf_blank_pages'] = blank
        raw.extra['pdf_model_text_review_pages'] = sorted(set(model_review))
    except Exception as exc:
        raw.extra.setdefault('enhancer_warnings', []).append(f'pdf_coverage_check_failed:{type(exc).__name__}')
    return raw


def verified_blank_pages(doc):
    count = doc.metadata.page_count
    return {page for page in doc.parse_info.pdf_blank_pages if count and 1 <= page <= count}


def coverage_issues(doc):
    count = doc.metadata.page_count
    if doc.source.file_type != 'pdf' or count is None:
        return []
    if count < 1:
        return [{'code': 'PDF_PAGE_COUNT_INVALID', 'severity': 'error', 'message': 'PDF page count must be positive'}]
    covered, issues = set(), []
    for el in doc.elements:
        if el.type in {'page_break', 'link'} or not element_text(el).strip():
            continue
        if el.type == 'image' and el.image.is_decorative:
            continue
        if el.page_span:
            first, last = el.page_span
            if not (1 <= first <= last <= count) or (el.page is not None and not first <= el.page <= last):
                issues.append({'code': 'PDF_PAGE_LOCATION_INVALID', 'severity': 'error',
                               'message': f'Invalid page span for {el.id}'})
                continue
            covered.update(range(first, last + 1))
        elif el.page is not None:
            if not 1 <= el.page <= count:
                issues.append({'code': 'PDF_PAGE_LOCATION_INVALID', 'severity': 'error',
                               'message': f'Page outside physical PDF for {el.id}'})
            else:
                covered.add(el.page)
    missing = sorted(set(range(1, count + 1)) - covered - verified_blank_pages(doc))
    if missing:
        issues.append({'code': 'PDF_PAGE_UNCOVERED', 'severity': 'error',
                       'message': 'No readable content or verified blank evidence for PDF pages: ' + ', '.join(map(str, missing))})
    return issues
