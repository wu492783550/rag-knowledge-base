"""Shared content completeness checks for AST assessment and RAG export."""
from doc_parser.util.content import element_text

REVIEW_WARNING_PREFIXES = (
    'image_content_missing:', 'chart_content_missing:', 'pdf_ocr_failed:',
    'pdf_table_numeric_conflict:', 'pdf_page_unreadable:', 'window_overlap_partial_preserved',
    'image_ocr_low_confidence:', 'pdf_ocr_low_confidence:',
    'pdf_ocr_layout_review:', 'pdf_ocr_text_disagreement:', 'image_ocr_layout_review:',
    'xlsx_formula_result_missing:', 'xlsx_formula_result_unverified:', 'xlsx_number_format_review:', 'xlsx_cell_error:',
    'image_chart_review:',
    'docx_numbering_review:', 'docx_math_review:', 'docx_image_review:', 'docx_footnote_review:',
    'pdf_coverage_check_failed:',
    'pdf_annotations_review:', 'cross_page_table_review:', 'table_image_review:',
    'pdf_native_text_incomplete:', 'pdf_native_text_order:',
    'pdf_mineru_tier_timeout:',
)


def image_description(image):
    text = (image.vlm_description or '').strip()
    return '' if text == 'suspected_chart' else text


def image_has_content(image):
    return bool((image.ocr_text or '').strip() or image_description(image))


def chart_has_content(chart):
    return bool(chart.data and any(any(value.strip() for value in row) for row in chart.data.rows))


def content_review_reasons(doc, warnings=None):
    policy = doc.parse_info.indexing_policy
    descriptions = {el.id for el in doc.elements if el.type == 'image' and image_description(el.image)
                    and (el.image.vlm_verified or policy.allow_unverified_vlm)}
    reasons = []
    if not policy.allow_unverified_model_text:
        reasons.extend(f'pdf_model_text_unverified:{page}' for page in doc.parse_info.pdf_model_text_review_pages)
    for warning in doc.parse_info.warnings if warnings is None else warnings:
        if warning.startswith('pdf_ocr_layout_unstructured:') and not policy.allow_unstructured_ocr:
            reasons.append(warning)
        if not warning.startswith(REVIEW_WARNING_PREFIXES):
            continue
        if warning.startswith('image_chart_review:') and warning.split(':', 1)[1] in descriptions:
            continue
        reasons.append(warning)
    for el in doc.elements:
        if el.type == 'table':
            from doc_parser.util.table_fragments import fragment_problem
            problem = fragment_problem(el.table)
            if problem:
                reasons.append(f'table_fragment_review:{el.id}:{problem}')
        if el.type == 'table' and el.table.inferred_header and not el.table.header_confirmed and not policy.allow_inferred_headers:
            reasons.append(f'table_header_inferred:{el.id}')
        if el.type == 'image' and image_description(el.image) and not el.image.vlm_verified and not policy.allow_unverified_vlm:
            reasons.append(f'image_vlm_unverified:{el.id}')
        if el.type == 'image' and not el.image.is_decorative and not image_has_content(el.image):
            reasons.append(f'image_content_missing:{el.id}')
        elif el.type == 'chart' and not chart_has_content(el.chart):
            reasons.append(f'chart_content_missing:{el.id}')
    from doc_parser.util.table_images import locate_cell, recognized_image_text, bound_image_text_present
    images = {el.id: el for el in doc.elements if el.type == 'image'}
    tables = {el.id: el.table for el in doc.elements if el.type == 'table'}
    for image in images.values():
        if (image.image.table_cell is not None and image.image.text_in_elements
                and not bound_image_text_present(image, tables)):
            reasons.append(f'table_image_review:{image.id}:missing_cell_text')
    for el in doc.elements:
        if el.type != 'table':
            continue
        for cell in [*el.table.headers, *(cell for row in el.table.rows for cell in row)]:
            for image_id, text in cell.image_texts.items():
                image = images.get(image_id)
                location = image.image.table_cell if image else None
                if (location is None or location.table_id != el.id
                        or locate_cell(el.table, location.row, location.col) is not cell
                        or not image.image.text_in_elements or text != recognized_image_text(image.image)):
                    reasons.append(f'table_image_review:{el.id}:{image_id}:stale_or_unresolved')
    if not any(element_text(el).strip() for el in doc.elements
               if not (el.type == 'image' and el.image.is_decorative)):
        reasons.append('EMPTY_EXTRACT')
    return list(dict.fromkeys(reasons))
