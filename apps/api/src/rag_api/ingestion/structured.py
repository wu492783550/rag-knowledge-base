"""Build immutable previews with the shared structure and provenance rules."""
import hashlib
import json
import os
import re
import subprocess
import sys
from dataclasses import dataclass, field
from itertools import groupby
from pathlib import Path

from infra.document_parser.parse_upload import is_pdf_ocr_review, is_pptx_review, is_table_review
from infra.document_parser.text_adapter import parse_text

from rag_api.ingestion.parser import ParserFailure
from rag_core.adaptive_structure import split_adaptive
from rag_core.chunking import CHUNKER_VERSION
from rag_core.document_sources import (
    FORMATS,
    MAX_RESPONSE_BYTES,
    RENDERER_VERSION,
    RUNTIME_ERRORS,
    SCHEMA_VERSION,
    attach_chunk_sources,
    attach_document_chunk_sources,
)
from rag_core.structure_splitter import split_structured

LEGACY_PROFILE = ('p0-parser-v1', CHUNKER_VERSION)
STRUCTURED_PROFILE = (RENDERER_VERSION, 'structure-v4-4096-0')
LEGACY_DOCX_PROFILE = (RENDERER_VERSION, 'structure-v4-4096-0-docx-v2')
DOCX_NO_HEADER_PROFILE = (RENDERER_VERSION, 'structure-v4-4096-0-docx-v3')
DOCX_V4_PROFILE = (RENDERER_VERSION, 'structure-v4-4096-0-docx-v4')
DOCX_PROFILE = (RENDERER_VERSION, 'structure-v4-4096-0-docx-v5')
LEGACY_PDF_TABLE_PREVIEW_PROFILE = (RENDERER_VERSION, 'structure-v4-4096-0-table-preview-v1')
PDF_CONTINUOUS_TABLE_PROFILE = (RENDERER_VERSION, 'structure-v4-4096-0-table-preview-v2')
PDF_TABLE_PREVIEW_PROFILE = (RENDERER_VERSION, 'structure-v4-4096-0-table-preview-v3')
PDF_SCAN_V4_PROFILE = (RENDERER_VERSION, 'structure-v4-4096-0-pdf-scan-v4')
PDF_SCAN_V5_PROFILE = (RENDERER_VERSION, 'structure-v4-4096-0-pdf-scan-v5')
PDF_SCAN_V6_PROFILE = (RENDERER_VERSION, 'structure-v4-4096-0-pdf-scan-v6')
PDF_SCAN_PROFILE = (RENDERER_VERSION, 'structure-v4-4096-0-pdf-scan-v7')
LEGACY_PPTX_PREVIEW_PROFILE = (RENDERER_VERSION, 'structure-v4-4096-0-pptx-preview-v1')
PPTX_SLIDE_PREVIEW_PROFILE = (RENDERER_VERSION, 'structure-v4-4096-0-pptx-preview-v2')
PPTX_PREVIEW_PROFILE = (RENDERER_VERSION, 'structure-v4-4096-0-pptx-preview-v3')
XLSX_PROFILE = (RENDERER_VERSION, 'structure-v4-4096-0-xlsx-v2')
PPTX_PREVIEW_PROFILES = {LEGACY_PPTX_PREVIEW_PROFILE, PPTX_SLIDE_PREVIEW_PROFILE, PPTX_PREVIEW_PROFILE}
VERIFIED_OFFICE_PROFILES = {DOCX_PROFILE, DOCX_V4_PROFILE, PPTX_PREVIEW_PROFILE, XLSX_PROFILE}
STRUCTURED_CHARACTER_LIMITS = {
    (RENDERER_VERSION, 'structure-v4-512-0'): 512,
    STRUCTURED_PROFILE: 4096,
    LEGACY_DOCX_PROFILE: 4096,
    DOCX_NO_HEADER_PROFILE: 4096,
    DOCX_V4_PROFILE: 4096,
    DOCX_PROFILE: 4096,
    LEGACY_PDF_TABLE_PREVIEW_PROFILE: 4096,
    PDF_CONTINUOUS_TABLE_PROFILE: 4096,
    PDF_TABLE_PREVIEW_PROFILE: 4096,
    PDF_SCAN_V4_PROFILE: 4096,
    PDF_SCAN_V5_PROFILE: 4096,
    PDF_SCAN_V6_PROFILE: 4096,
    PDF_SCAN_PROFILE: 4096,
    PPTX_PREVIEW_PROFILE: 4096,
    PPTX_SLIDE_PREVIEW_PROFILE: 4096,
    XLSX_PROFILE: 4096,
    LEGACY_PPTX_PREVIEW_PROFILE: 4096,
}
STRUCTURED_UPLOAD_PROFILES = {
    '.docx': DOCX_PROFILE, '.pdf': PDF_SCAN_PROFILE, '.pptx': PPTX_PREVIEW_PROFILE,
    '.xlsx': XLSX_PROFILE, '.txt': STRUCTURED_PROFILE, '.md': STRUCTURED_PROFILE,
    '.markdown': STRUCTURED_PROFILE,
}
QUALITY_BASE_PROFILES = {(renderer, chunker + '-q5'): (renderer, chunker)
                         for renderer, chunker in STRUCTURED_UPLOAD_PROFILES.values()}
STRUCTURED_UPLOAD_PROFILES = {suffix: (renderer, chunker + '-q5')
                              for suffix, (renderer, chunker) in STRUCTURED_UPLOAD_PROFILES.items()}
PDF_LAYOUT_NOTICE_PROFILE = (PDF_SCAN_PROFILE[0], PDF_SCAN_PROFILE[1] + '-q6')
QUALITY_BASE_PROFILES[PDF_LAYOUT_NOTICE_PROFILE] = PDF_SCAN_PROFILE
STRUCTURED_UPLOAD_PROFILES['.pdf'] = PDF_LAYOUT_NOTICE_PROFILE
STRUCTURED_CHARACTER_LIMITS.update({profile: STRUCTURED_CHARACTER_LIMITS[base]
                                   for profile, base in QUALITY_BASE_PROFILES.items()})
UPLOAD_FORMATS = FORMATS | {'.md', '.markdown', '.txt'}
REVIEW_LOCATION_PATTERNS = {
    reason: re.compile(pattern)
    for pattern, reasons in (
        (r'[1-9][0-9]*', (
            'pdf_table_numeric_conflict', 'pdf_ocr_low_confidence', 'pdf_ocr_text_disagreement', 'pdf_ocr_layout_review',
            'pdf_ocr_layout_unstructured', 'pdf_ocr_failed', 'pdf_page_unreadable',
        )),
        (r'e[1-9][0-9]*', (
            'image_ocr_low_confidence', 'image_ocr_layout_review', 'image_content_missing',
            'table_header_inferred',
        )),
        (r'.{1,31}![A-Z]{1,3}[1-9][0-9]{0,6}', (
            'xlsx_formula_result_missing', 'xlsx_formula_result_unverified', 'xlsx_number_format_review', 'xlsx_cell_error',
        )),
        (r'[1-9][0-9]*', ('chart_content_missing',)),
        (r'body:[0-9]+(?::row:[0-9]+:cell:[0-9]+:block:[0-9]+)*', (
            'docx_numbering_review', 'docx_math_review', 'docx_image_review', 'docx_footnote_review',
        )),
    )
    for reason in reasons
}


def review_locations(payload):
    if not isinstance(payload, dict):
        return {}
    locations = {}
    for reason, pattern in REVIEW_LOCATION_PATTERNS.items():
        if not isinstance(examples := payload.get(reason), list):
            continue
        locations[reason] = list(dict.fromkeys(
            example for example in examples[:3]
            if isinstance(example, str) and len(example) <= 64
            and example.isprintable() and pattern.fullmatch(example)
        ))
    return locations


def pdf_review_pages(reasons):
    locations = {}
    for reason in reasons:
        if not isinstance(reason, str):
            continue
        kind, _, detail = reason.partition(':')
        pattern = REVIEW_LOCATION_PATTERNS.get(kind)
        page = detail.partition(':')[0]
        if kind.startswith('pdf_') and pattern and len(page) <= 8 and pattern.fullmatch(page):
            locations.setdefault(kind, set()).add(page)
    return {kind: sorted(pages, key=int) for kind, pages in locations.items()}


def parse_structured(source: Path, command: list[str] | None, *, allow_table_review=False,
                     continuous_tables=False, allow_pptx_review=False,
                     preserve_docx_single_row=False, preserve_docx_unmarked_rows=False,
                     verify_office_content=False, prefer_light_pdf=False, scan_pdf=False,
                     rotate_empty_scan=False, scan_tables=False, verify_table_cells=False,
                     localized_quality=False, scan_layout_notices=False, trace_file=None, memory_recovery=False) -> dict:
    if source.suffix in FORMATS:
        script = Path(__file__).resolve().parents[5] / 'infra/document_parser/parse_upload.py'
        output = source.with_name('parsed.json')
        arguments = [source.suffix, '-']
        if memory_recovery:
            arguments.append('--memory-recovery-ocr')
        if localized_quality:
            arguments.append('--localized-quality')
        if scan_layout_notices:
            arguments.append('--scan-layout-notices')
        if allow_table_review:
            arguments.append('--table-review-preview')
        if continuous_tables:
            arguments.append('--continuous-pdf-tables')
        if allow_pptx_review:
            arguments.append('--pptx-review-preview')
        if preserve_docx_single_row:
            arguments.append('--preserve-docx-single-row')
        if preserve_docx_unmarked_rows:
            arguments.append('--preserve-docx-unmarked-rows')
        if verify_office_content:
            arguments.append('--verify-office-content')
        if prefer_light_pdf:
            arguments.append('--prefer-light-pdf')
        if scan_pdf:
            arguments.append('--scan-pdf')
        if rotate_empty_scan:
            arguments.append('--rotate-empty-scan')
        if verify_table_cells:
            arguments.append('--verify-table-cells')
        if scan_tables:
            arguments.append('--scan-tables')
        with source.open('rb') as original, output.open('wb') as result:
            subprocess.run(
                [*(command or [sys.executable, '-B', str(script)]), *arguments],
                stdin=original, stdout=result, stderr=subprocess.DEVNULL, check=True,
                cwd=source.parent,
                env={**os.environ, 'RAG_PARSER_TRACE_FILE': str(trace_file)} if trace_file else None,
            )
        if output.stat().st_size > MAX_RESPONSE_BYTES:
            raise ParserFailure('parsed_document_too_large')
        return json.loads(output.read_bytes())

    return parse_text(source.read_bytes(), schema_version=SCHEMA_VERSION, renderer_version=RENDERER_VERSION,
                      localized_quality=localized_quality)


@dataclass
class _SourceChunk:
    page_content: str
    metadata: dict = field(default_factory=dict)


def _split_long(text: str, budget: int, overlap: int) -> list[str]:
    # The frozen preview profile has zero overlap. Keep every character up
    # to the nearest paragraph, line, sentence, or word boundary.
    parts = []
    while len(text) > budget:
        end = budget
        for separator in ('\n\n', '\n', '。', '！', '？', '. ', '! ', '? ', ' '):
            boundary = text.rfind(separator, 0, budget)
            if boundary >= 0:
                end = boundary + len(separator)
                break
        if part := text[:end].strip():
            parts.append(part)
        text = text[end:]
    if part := text.strip():
        parts.append(part)
    return parts


def configured_segments(parsed, rules):
    text = parsed['markdown']
    size, overlap, separator = rules['length'], rules['overlap'], rules['separator']
    source = text
    offsets = None
    if rules['remove_links'] or rules['clean_whitespace']:
        from array import array

        patterns = []
        if rules['remove_links']:
            patterns.append(r'(?P<link>https?://[^\s<>，。；！？]+|[\w.+-]+@[\w.-]+\.[\w-]+)')
        if rules['clean_whitespace']:
            patterns.append(r'(?P<space>\s+)')
        offsets = array('I')
        parts = []
        cursor = 0
        for match in re.finditer('|'.join(patterns), source, re.I):
            parts.append(source[cursor:match.start()])
            offsets.extend(range(cursor, match.start()))
            if match.lastgroup == 'space':
                parts.append(' ')
                offsets.append(match.start())
            cursor = match.end()
        parts.append(source[cursor:])
        offsets.extend(range(cursor, len(source)))
        text = ''.join(parts)
    documents = []
    start = 0
    while start < len(text):
        end = min(start + size, len(text))
        if separator and end < len(text):
            boundary = text.rfind(separator, start + size // 2, end)
            if boundary >= 0:
                end = boundary + len(separator)
        cleaned = text[start:end].strip()
        if cleaned:
            left = offsets[start] if offsets is not None else start
            right = offsets[end - 1] + 1 if offsets is not None else end
            chunk = _SourceChunk(source[left:right])
            attach_chunk_sources(chunk, parsed, left)
            chunk.page_content = cleaned
            documents.append(chunk)
        if end == len(text):
            break
        start = max(start + 1, end - overlap)
    if not documents:
        raise ParserFailure('empty_document')
    return documents


def chunk_parsed(parsed: dict, fingerprint: str, *, max_chars: int, segment_rules=None,
                 allow_table_review=False, allow_pptx_review=False,
                 split_review_by_slide=False, allow_pdf_ocr_review=False,
                 isolate_articles=False, allow_unreadable_pages=False) -> list[dict]:
    if code := parsed.get('code'):
        if code == 'MEMORY_LIMIT':
            raise ParserFailure('parsing_memory_limit')
        if code in RUNTIME_ERRORS:
            raise RuntimeError('document_parser_unavailable')
        if code == 'QUALITY_REVIEW_REQUIRED':
            raise ParserFailure('quality_review_required', review_locations(parsed.get('review_locations')))
        if code == 'RESULT_TOO_LARGE':
            raise ParserFailure('parsed_document_too_large')
        raise ParserFailure('invalid_document')
    if (
        parsed.get('schema_version') != SCHEMA_VERSION
        or parsed.get('renderer_version') != RENDERER_VERSION
        or parsed.get('source_sha256') != fingerprint
    ):
        raise RuntimeError('invalid_parser_artifact')
    if parsed.get('ready_for_indexing') is not True:
        reasons = parsed.get('review_reasons')
        if allow_pptx_review and is_pptx_review(reasons):
            marker = 'review_required'
        elif allow_table_review and is_table_review(reasons):
            marker = 'table_review'
        elif allow_pdf_ocr_review and is_pdf_ocr_review(reasons, allow_unreadable=allow_unreadable_pages):
            marker = 'review_required'
        elif reasons == ['text_quality_review'] and parsed.get('publication_quality', {}).get('accepted') is False:
            marker = 'review_required'
        else:
            raise ParserFailure('quality_review_required')
        review_ids = {item for reason in reasons for item in reason.split(':')[1:]}
        review_pages = {int(page) for page in review_ids if page.isascii() and page.isdigit()}
        affected = set(parsed.get('publication_quality', {}).get('affected_locations', []))
        parsed = parsed | {'sources': [
            source | {marker: True} if (source.get('element_id') in review_ids
                or str(source.get('line')) in affected or source.get('element_id') in affected
                or (allow_pdf_ocr_review and source.get('page') in review_pages)) else source
            for source in parsed['sources']
        ]}
    markdown = parsed['markdown']
    if not markdown.strip():
        raise ParserFailure('empty_document')
    documents = []
    if segment_rules and parsed.get('ready_for_indexing') is True:
        documents = configured_segments(parsed, segment_rules)
    elif split_review_by_slide and parsed.get('ready_for_indexing') is not True:
        # Scope matching to this slide so repeated headings remain locatable.
        for _, sources in groupby(parsed['sources'], key=lambda source: source.get('page')):
            first, *remaining = sources
            start, end = first['start'], (remaining[-1] if remaining else first)['end']
            page_documents = [_SourceChunk(text) for text in _split_long(markdown[start:end], max_chars, 0)]
            attach_document_chunk_sources(page_documents, parsed, start, end)
            documents.extend(page_documents)
    else:
        result = split_adaptive(markdown, max_chars=max_chars, split_long=_split_long,
                                split_structured=split_structured, isolate_articles=isolate_articles)
        documents = [_SourceChunk(text) for text in result.chunks]
        attach_document_chunk_sources(documents, parsed)
    chunks = []
    for ordinal, document in enumerate(documents):
        provenance = document.metadata['rag_source_v1']
        paths = [span.get('heading_path', []) for span in provenance['spans']]
        heading = max((path for path in paths if path), key=len, default=[])
        text_hash = hashlib.sha256(document.page_content.encode()).hexdigest()
        chunks.append({
            'ordinal': ordinal, 'text': document.page_content, 'text_hash': text_hash,
            'chunk_id': f'{ordinal}:{text_hash}', 'heading_path': heading,
            'location': provenance,
        })
    return chunks
