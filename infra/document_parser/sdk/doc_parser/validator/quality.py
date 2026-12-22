from __future__ import annotations

from typing import Any

from doc_parser.orchestrator.job import QualityReport
from doc_parser.schema.document import Document, HeadingElement, ImageElement, TableElement

PASS_THRESHOLD = 0.72

WEIGHTS: dict[str, float] = {
    "text_extract_rate": 0.20,
    "garbled_rate": 0.15,
    "empty_element_rate": 0.10,
    "heading_ok": 0.10,
    "table_integrity": 0.20,
    "image_caption_rate": 0.10,
    "dup_rate": 0.08,
    "order_ok": 0.07,
}

HARD_GARBLED = 0.05
HARD_EMPTY = 0.20
HARD_TABLE = 0.8
CHARS_PER_PAGE_REF = 400.0
DUP_REF = 0.15

ERROR_CODES = frozenset({"ENCRYPTED", "TIMEOUT", "UNSUPPORTED", "EMPTY_EXTRACT"})


def clip01(value: float) -> float:
    return max(0.0, min(1.0, value))


def heading_ok_score(doc: Document) -> float:
    levels = [el.level for el in doc.elements if isinstance(el, HeadingElement)]
    if not levels:
        return 0.4
    prev = levels[0]
    for level in levels[1:]:
        if level > prev + 1:
            return 0.4
        prev = level
    return 1.0


def table_integrity(doc: Document) -> float | None:
    tables = [el for el in doc.elements if isinstance(el, TableElement)]
    if not tables:
        return None
    good = 0
    for el in tables:
        rows = el.table.rows
        if not rows:
            continue
        cells = [*el.table.headers, *(c for row in rows for c in row)]
        if any(c.rowspan > 1 or c.colspan > 1 for c in cells) or el.table.header_row_count > 1:
            from doc_parser.exporters.tables import render_table
            from doc_parser.errors import ParserError
            try:
                render_table(el.table)
            except ParserError:
                continue
        else:
            width = len(el.table.headers) or len(rows[0])
            if any(len(r) != width for r in rows):
                continue
        headers = el.table.headers
        if headers and all(not c.content_text().strip() for c in headers):
            continue
        good += 1
    return good / len(tables)


def image_caption_rate(doc: Document) -> float | None:
    images = [el for el in doc.elements if isinstance(el, ImageElement) and not el.image.is_decorative]
    if not images:
        return None
    tagged = 0
    for el in images:
        if el.image.ocr_text or el.image.vlm_description:
            tagged += 1
    return tagged / len(images)


def order_ok(doc: Document) -> float:
    pages = [el.page for el in doc.elements if el.page is not None]
    if not pages:
        return 1.0
    return 1.0 if pages == sorted(pages) else 0.0


def element_text(el: object) -> str:
    from doc_parser.util.content import element_text as content_text
    return content_text(el)


def collect_raw_metrics(doc: Document) -> dict[str, float | None]:
    pages = doc.metadata.page_count or max((g.page for g in doc.page_geometry), default=1)
    pages = max(pages, 1)
    if doc.source.file_type == 'pdf':
        from doc_parser.validator.pdf_pages import verified_blank_pages
        pages = max(1, pages - len(verified_blank_pages(doc)))
    texts = [element_text(el) for el in doc.elements if el.type not in {'image', 'chart', 'page_break', 'link'}]
    chars = sum(len(t) for t in texts)
    empty = 0
    garbled = 0
    total_chars = 0
    for t in texts:
        if not t.strip():
            empty += 1
        total_chars += len(t)
        garbled += sum(1 for ch in t if ord(ch) < 32 and ch not in "\n\t\r")
        garbled += t.count("\ufffd")
    n_el = max(len(texts), 1)
    garbled_rate = (garbled / total_chars) if total_chars else 0.0

    seen: dict[str, int] = {}
    for t in texts:
        key = t.strip()
        if len(key) >= 20:
            seen[key] = seen.get(key, 0) + 1
    dup_chars = sum(len(k) * (c - 1) for k, c in seen.items() if c > 1)
    dup_rate = (dup_chars / chars) if chars else 0.0

    return {
        # Without a known physical page count, density says nothing about loss.
        "text_extract_rate": min(1.0, (chars / pages) / CHARS_PER_PAGE_REF)
            if doc.source.file_type == 'pdf' and doc.metadata.page_count is not None else None,
        "garbled_rate": clip01(1.0 - garbled_rate / HARD_GARBLED) if HARD_GARBLED else 1.0,
        "empty_element_rate": clip01(1.0 - (empty / n_el) / HARD_EMPTY),
        "heading_ok": heading_ok_score(doc),
        "table_integrity": table_integrity(doc),
        "image_caption_rate": image_caption_rate(doc),
        "dup_rate": clip01(1.0 - dup_rate / DUP_REF),
        "order_ok": order_ok(doc),
        "_raw_garbled": garbled_rate,
        "_raw_empty": empty / n_el,
        "_raw_table": table_integrity(doc),
        "_chars_per_page": chars / pages,
    }


def synthesize_score(metrics: dict[str, float | None]) -> tuple[float, dict[str, float], dict[str, float]]:
    present = {k: float(metrics[k]) for k in WEIGHTS if metrics.get(k) is not None}
    weight_sum = sum(WEIGHTS[k] for k in present)
    if weight_sum <= 0:
        return 0.0, {}, {}
    used = {k: WEIGHTS[k] / weight_sum for k in present}
    scored = {k: clip01(present[k]) for k in present}
    score = sum(used[k] * scored[k] for k in present)
    return clip01(score), scored, used


def has_error_issue(issues: list[dict[str, Any]]) -> bool:
    return any(i.get("severity") == "error" for i in issues)


def should_upgrade(raw: dict[str, float | None], has_tables: bool) -> bool:
    garbled = float(raw.get("_raw_garbled") or 0.0)
    empty = float(raw.get("_raw_empty") or 0.0)
    extract = float(raw.get("text_extract_rate") or 0.0)
    table = raw.get("_raw_table")
    if garbled > HARD_GARBLED:
        return True
    if empty > HARD_EMPTY:
        return True
    if raw.get('text_extract_rate') is not None and extract < 0.3:
        return True
    if has_tables and table is not None and table < HARD_TABLE:
        return True
    return False


def _verified_continued_table_covers_pdf(doc):
    from doc_parser.util.table_fragments import fragment_problem
    from doc_parser.validator.pdf_pages import verified_blank_pages

    if doc.source.file_type != 'pdf' or not doc.metadata.page_count:
        return False
    verified = {warning.partition(':')[2] for warning in doc.parse_info.warnings
                if warning.startswith('pdf_native_table_verified:')}
    pages = set()
    for el in doc.elements:
        if isinstance(el, TableElement) and el.table.header_confirmed and not fragment_problem(el.table):
            fragments = el.table.fragments
            if len(fragments) >= 2 and all(part.fragment_id in verified for part in fragments):
                pages.update(part.page for part in fragments)
    return bool(pages) and pages == set(range(1, doc.metadata.page_count + 1)) - verified_blank_pages(doc)


def evaluate(doc: Document, extra_issues: list[dict[str, Any]] | None = None, *, thresholds=None) -> QualityReport:
    from doc_parser.infra.config import ValidatorConfig
    thresholds = thresholds or ValidatorConfig()
    raw = collect_raw_metrics(doc)
    issues = list(extra_issues or [])
    from doc_parser.util.content import element_text
    from doc_parser.validator.pdf_pages import coverage_issues, verified_blank_pages
    issues.extend(coverage_issues(doc))
    if (doc.parse_info.adapter == 'pdf_ocr' and verified_blank_pages(doc) and doc.elements
            and not issues and all(el.source_ref and el.source_ref.adapter == 'pdf_native_text'
                                   for el in doc.elements if element_text(el).strip())):
        # All non-blank pages were checked against their native text. Density is
        # not evidence of a missing page in a verified short document.
        raw['text_extract_rate'] = None
    from doc_parser.validator.content import content_review_reasons
    for reason in content_review_reasons(doc):
        issues.append({'code': reason.split(':', 1)[0].upper(), 'severity': 'error', 'message': reason})
    for err in doc.errors:
        if err.code in ERROR_CODES or err.severity == "error":
            issues.append({"code": err.code, "severity": "error", "message": err.message})
    score, scored, used = synthesize_score(raw)
    for code, value, limit in (
        ('GARBLED_TEXT', raw['_raw_garbled'], thresholds.garbled_rate),
        ('EMPTY_ELEMENTS', raw['_raw_empty'], thresholds.empty_element_rate),
    ):
        if value is not None and value > limit:
            issues.append({'code': code, 'severity': 'error', 'message': f'{code} exceeds configured threshold'})
    if raw['_raw_table'] is not None and raw['_raw_table'] < thresholds.table_integrity:
        issues.append({'code': 'TABLE_INCOMPLETE', 'severity': 'error', 'message': 'Table structure requires review'})
    if raw['text_extract_rate'] is not None and raw['text_extract_rate'] < thresholds.text_extract_rate:
        severity = 'warning' if _verified_continued_table_covers_pdf(doc) else 'error'
        issues.append({'code': 'SPARSE_PDF_TEXT', 'severity': severity,
                       'message': 'Known PDF pages have sparse text'})
    if score < thresholds.pass_threshold:
        issues.append({'code': 'LOW_QUALITY', 'severity': 'error', 'message': 'Quality score below configured threshold'})
    passed = score >= thresholds.pass_threshold and not has_error_issue(issues)
    if should_upgrade(raw, any(isinstance(el, TableElement) for el in doc.elements)):
        issues.append({"code": "UPGRADE_TIER", "severity": "warning", "message": "hard threshold: consider MinerU upgrade"})
    return QualityReport(score=score, metrics=scored, issues=issues, passed=passed, used_weights=used)
