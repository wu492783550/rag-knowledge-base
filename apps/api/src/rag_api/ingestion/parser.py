"""Spawn-only parsing isolation with parent-enforced wall, CPU and RSS budgets."""
import hashlib
import json
import logging
import multiprocessing
import time
from dataclasses import asdict
from pathlib import Path
from tempfile import TemporaryDirectory

import psutil


class ParserFailure(ValueError):
    def __init__(self, code, review_locations=None):
        self.code = code
        self.review_locations = review_locations
        super().__init__(code)


def _child(source, output, profile, parser_command, fingerprint, trace_file=None, memory_recovery=False, segment_rules=None):
    from rag_api.ingestion.structured import (
        DOCX_NO_HEADER_PROFILE,
        DOCX_PROFILE,
        DOCX_V4_PROFILE,
        LEGACY_DOCX_PROFILE,
        LEGACY_PDF_TABLE_PREVIEW_PROFILE,
        LEGACY_PROFILE,
        PDF_CONTINUOUS_TABLE_PROFILE,
        PDF_LAYOUT_NOTICE_PROFILE,
        PDF_SCAN_PROFILE,
        PDF_SCAN_V4_PROFILE,
        PDF_SCAN_V5_PROFILE,
        PDF_SCAN_V6_PROFILE,
        PDF_TABLE_PREVIEW_PROFILE,
        PPTX_PREVIEW_PROFILE,
        PPTX_PREVIEW_PROFILES,
        PPTX_SLIDE_PREVIEW_PROFILE,
        QUALITY_BASE_PROFILES,
        STRUCTURED_CHARACTER_LIMITS,
        VERIFIED_OFFICE_PROFILES,
        chunk_parsed,
        parse_structured,
    )
    from rag_core.chunking import chunk_blocks
    from rag_core.parsing import ParseError, parse_document

    try:
        source = Path(source)
        if profile == LEGACY_PROFILE:
            result = {'chunks': [asdict(c) for c in chunk_blocks(parse_document(source))]}
        elif profile in STRUCTURED_CHARACTER_LIMITS:
            scan_layout_notices = profile == PDF_LAYOUT_NOTICE_PROFILE
            localized_quality = profile in QUALITY_BASE_PROFILES
            profile = QUALITY_BASE_PROFILES.get(profile, profile)
            is_pdf = source.suffix == '.pdf'
            scan_pdf = is_pdf and profile in (PDF_SCAN_PROFILE, PDF_SCAN_V4_PROFILE, PDF_SCAN_V5_PROFILE, PDF_SCAN_V6_PROFILE)
            allow_table_review = is_pdf and profile in (LEGACY_PDF_TABLE_PREVIEW_PROFILE, PDF_CONTINUOUS_TABLE_PROFILE,
                                                         PDF_TABLE_PREVIEW_PROFILE, PDF_SCAN_PROFILE, PDF_SCAN_V4_PROFILE, PDF_SCAN_V5_PROFILE, PDF_SCAN_V6_PROFILE)
            allow_pptx_review = source.suffix == '.pptx' and profile in PPTX_PREVIEW_PROFILES
            parsed = parse_structured(
                source, parser_command, allow_table_review=allow_table_review,
                continuous_tables=is_pdf and profile in (PDF_CONTINUOUS_TABLE_PROFILE, PDF_TABLE_PREVIEW_PROFILE, PDF_SCAN_PROFILE, PDF_SCAN_V4_PROFILE, PDF_SCAN_V5_PROFILE, PDF_SCAN_V6_PROFILE),
                prefer_light_pdf=is_pdf and profile in (PDF_TABLE_PREVIEW_PROFILE, PDF_SCAN_PROFILE, PDF_SCAN_V4_PROFILE, PDF_SCAN_V5_PROFILE, PDF_SCAN_V6_PROFILE),
                scan_pdf=scan_pdf, rotate_empty_scan=is_pdf and profile in (PDF_SCAN_PROFILE, PDF_SCAN_V5_PROFILE, PDF_SCAN_V6_PROFILE),
                scan_tables=is_pdf and profile in (PDF_SCAN_PROFILE, PDF_SCAN_V6_PROFILE),
                verify_table_cells=is_pdf and profile == PDF_SCAN_PROFILE,
                localized_quality=localized_quality, scan_layout_notices=scan_layout_notices,
                memory_recovery=memory_recovery,
                allow_pptx_review=allow_pptx_review,
                preserve_docx_single_row=source.suffix == '.docx' and profile == LEGACY_DOCX_PROFILE,
                preserve_docx_unmarked_rows=source.suffix == '.docx' and profile in (
                    DOCX_PROFILE, DOCX_V4_PROFILE, DOCX_NO_HEADER_PROFILE),
                verify_office_content=profile in VERIFIED_OFFICE_PROFILES,
                trace_file=trace_file,
            )
            result = {'chunks': chunk_parsed(
                          parsed, fingerprint, segment_rules=segment_rules, max_chars=STRUCTURED_CHARACTER_LIMITS[profile],
                          allow_table_review=allow_table_review, allow_pptx_review=allow_pptx_review,
                          allow_pdf_ocr_review=is_pdf and profile in (PDF_TABLE_PREVIEW_PROFILE, PDF_SCAN_PROFILE, PDF_SCAN_V4_PROFILE, PDF_SCAN_V5_PROFILE, PDF_SCAN_V6_PROFILE),
                          allow_unreadable_pages=scan_pdf,
                          isolate_articles=profile == DOCX_PROFILE,
                          split_review_by_slide=profile in (PPTX_SLIDE_PREVIEW_PROFILE, PPTX_PREVIEW_PROFILE)),
                      'parsed': parsed}
        else:
            raise ParserFailure('processing_version_unavailable')
    except ParserFailure as exc:
        result = {'error': exc.code, 'review_locations': exc.review_locations}
    except ParseError as exc:
        result = {'error': exc.code}
    except ValueError as exc:
        known_errors = {
            'tokenizer_cache_missing', 'structured_unit_too_large',
            'parent_context_too_large', 'heading_context_too_large',
        }
        code = str(exc) if str(exc) in known_errors else 'invalid_document'
        result = {'error': code}
    except Exception:
        result = ({'error': 'invalid_document'} if profile == LEGACY_PROFILE
                  else {'retryable_error': 'document_parser_unavailable'})
    Path(output).write_text(json.dumps(result, ensure_ascii=False), encoding='utf-8')


def parse_isolated(data, filename, timeout=60, memory_bytes=512 * 1024 * 1024,
                   cpu_seconds=45, *, parser_version='p0-parser-v1',
                   chunker_version='structure-cl100k-v1-512-64', parser_command=None,
                   save_parsed=None, trace_file=None, segment_rules=None):
    from rag_api.ingestion.structured import STRUCTURED_UPLOAD_PROFILES

    profile = (parser_version, chunker_version)
    options = dict(profile=profile, parser_command=parser_command, save_parsed=save_parsed,
                   trace_file=trace_file, memory_bytes=memory_bytes)
    if segment_rules:
        options['segment_rules'] = segment_rules
    deadline = time.monotonic() + timeout
    try:
        return _parse_once(data, filename, deadline, cpu_seconds, **options)
    except _MemoryBudgetExceeded as exc:
        if Path(filename).suffix.lower() != '.pdf' or profile != STRUCTURED_UPLOAD_PROFILES['.pdf']:
            raise
        remaining_cpu = cpu_seconds - exc.cpu_used
    if remaining_cpu <= 0:
        raise ParserFailure('parsing_cpu_limit')
    if time.monotonic() >= deadline:
        raise ParserFailure('parsing_timeout')
    logging.getLogger(__name__).info('PDF parser reached memory limit; trying page OCR')
    return _parse_once(data, filename, deadline, remaining_cpu, memory_recovery=True, **options)


class _MemoryBudgetExceeded(ParserFailure):
    def __init__(self, cpu_used):
        super().__init__('parsing_memory_limit')
        self.cpu_used = cpu_used


def _parse_once(data, filename, deadline, cpu_seconds, *, profile, parser_command,
                save_parsed, trace_file, memory_bytes, memory_recovery=False, segment_rules=None):
    temp_root = Path(__file__).resolve().parents[5] / '.local' / 'tmp'
    temp_root.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=temp_root, prefix='parse-') as directory:
        # User filenames never become filesystem paths.
        source = Path(directory) / ('source' + Path(filename).suffix.lower())
        output = Path(directory) / 'result.json'
        source.write_bytes(data)
        process = multiprocessing.get_context('spawn').Process(
            target=_child, args=(str(source), str(output), profile,
                                 parser_command, hashlib.sha256(data).hexdigest(), trace_file, memory_recovery, segment_rules))
        process.start()
        monitor = psutil.Process(process.pid)
        cpu = 0.0
        try:
            while process.is_alive():
                if time.monotonic() >= deadline:
                    raise ParserFailure('parsing_timeout')
                try:
                    children = monitor.children(recursive=True)
                    cpu = sum(times.user + times.system for times in (
                        child.cpu_times() for child in [monitor, *children]))
                    if cpu > cpu_seconds:
                        raise ParserFailure('parsing_cpu_limit')
                    if sum(child.memory_info().rss for child in [monitor, *children]) > memory_bytes:
                        raise _MemoryBudgetExceeded(cpu)
                except psutil.NoSuchProcess:
                    continue
                process.join(0.05)
            process.join()
            if process.exitcode != 0 or not output.exists():
                raise ParserFailure('parser_process_failed')
            if output.stat().st_size > 64 * 1024 * 1024:
                raise ParserFailure('parsed_document_too_large')
            result = json.loads(output.read_text(encoding='utf-8'))
            if result.get('error') == 'parsing_memory_limit':
                raise _MemoryBudgetExceeded(cpu)
            if 'error' in result:
                raise ParserFailure(result['error'], result.get('review_locations'))
            if 'retryable_error' in result:
                raise RuntimeError(result['retryable_error'])
            if save_parsed is not None and 'parsed' in result:
                save_parsed(result['parsed'])
            # Source is display metadata, never an untrusted local path.
            for chunk in result['chunks']:
                chunk['source'] = filename
            return result['chunks']
        finally:
            if process.is_alive():
                for child in reversed(monitor.children(recursive=True)):
                    try:
                        child.kill()
                    except psutil.NoSuchProcess:
                        pass
                process.terminate()
                process.join(5)
                if process.is_alive():
                    process.kill()
                    process.join()
            process.close()
