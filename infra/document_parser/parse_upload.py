"""Invoke the independent Document Parser SDK through the Worker subprocess contract."""

import argparse
import json
import logging
import os
import sys
from pathlib import Path

TABLE_REVIEW_REASONS = {
    "TABLE_HEADER_INFERRED", "CROSS_PAGE_TABLE_REVIEW",
    "table_header_inferred", "cross_page_table_review",
    "PDF_TABLE_NUMERIC_CONFLICT", "pdf_table_numeric_conflict",
}
PPTX_REVIEW_REASONS = {
    "image_ocr_layout_review", "image_chart_review", "table_header_inferred",
}
PDF_OCR_PREVIEW_REASONS = {'pdf_ocr_layout_unstructured', 'pdf_ocr_layout_review',
                           'pdf_ocr_low_confidence', 'sparse_pdf_text', 'low_quality'}


def is_table_review(reasons):
    if not isinstance(reasons, list) or not reasons or not all(isinstance(reason, str) for reason in reasons):
        return False
    kinds = {reason.partition(":")[0] for reason in reasons}
    allowed = TABLE_REVIEW_REASONS
    if kinds & {'cross_page_table_review', 'pdf_table_numeric_conflict'}:
        allowed = allowed | {'SPARSE_PDF_TEXT'}
    return kinds <= allowed


def is_pptx_review(reasons):
    return isinstance(reasons, list) and bool(reasons) and all(
        isinstance(reason, str) and reason.partition(":")[0].lower() in PPTX_REVIEW_REASONS
        for reason in reasons
    )


def is_pdf_ocr_review(reasons, *, allow_unreadable=False):
    if not isinstance(reasons, list) or not all(isinstance(reason, str) for reason in reasons):
        return False
    kinds = {reason.partition(":")[0].lower() for reason in reasons}
    allowed = PDF_OCR_PREVIEW_REASONS
    if allow_unreadable:
        allowed = allowed | {'table_header_inferred', 'pdf_table_numeric_conflict', 'cross_page_table_review'}
        if any(reason.startswith('pdf_ocr_layout_unstructured:') and reason.endswith(':grid') for reason in reasons):
            allowed = allowed | {'table_incomplete'}
    if allow_unreadable and any(reason.startswith('pdf_page_unreadable:') for reason in reasons):
        allowed = allowed | {'pdf_page_unreadable', 'pdf_page_uncovered'}
    return 'pdf_ocr_layout_unstructured' in kinds and kinds <= allowed


def parse_artifact(plugin, data, filename, options, *, localized_quality, scan_layout_notices=False):
    from doc_parser.exporters import to_chunking_document
    document = plugin.parse_bytes(data, filename, options=options)
    result = to_chunking_document(document, source_name=filename,
                                  allow_review=True, continuous_tables=options.continuous_tables)
    quality = None
    if localized_quality:
        from publish_quality import document_quality
        quality = document_quality(document, result.review_reasons, scan_layout_notices=scan_layout_notices)
        result.ready_for_indexing = quality['accepted']
        if not result.ready_for_indexing and not result.review_reasons:
            result.review_reasons = ['text_quality_review']
    return result, quality


def main():
    arguments = argparse.ArgumentParser(description=__doc__)
    arguments.add_argument("--config", type=Path)
    arguments.add_argument("--check", action="store_true")
    arguments.add_argument("--table-review-preview", action="store_true")
    arguments.add_argument("--continuous-pdf-tables", action="store_true")
    arguments.add_argument("--pptx-review-preview", action="store_true")
    arguments.add_argument("--preserve-docx-single-row", action="store_true")
    arguments.add_argument("--preserve-docx-unmarked-rows", action="store_true")
    arguments.add_argument("--verify-office-content", action="store_true")
    arguments.add_argument("--prefer-light-pdf", action="store_true")
    arguments.add_argument("--memory-recovery-ocr", action="store_true")
    arguments.add_argument("--scan-pdf", action="store_true")
    arguments.add_argument("suffix", nargs="?", choices=(".docx", ".pdf", ".pptx", ".xlsx"))
    arguments.add_argument("output", nargs="?")
    arguments.add_argument("--rotate-empty-scan", action="store_true")
    arguments.add_argument("--scan-tables", action="store_true")
    arguments.add_argument("--verify-table-cells", action="store_true")
    arguments.add_argument("--localized-quality", action="store_true")
    arguments.add_argument('--scan-layout-notices', action='store_true')
    settings = arguments.parse_args()
    if not settings.check and (not settings.suffix or not settings.output):
        arguments.error("a file suffix and output destination are required")
    if (settings.table_review_preview or settings.continuous_pdf_tables) and settings.suffix != ".pdf":
        arguments.error("PDF table options require a PDF")
    if settings.pptx_review_preview and settings.suffix != ".pptx":
        arguments.error("PPTX review preview requires a PPTX")
    if (settings.preserve_docx_single_row or settings.preserve_docx_unmarked_rows) and settings.suffix != ".docx":
        arguments.error("DOCX table options require a DOCX")
    if not settings.check:
        os.environ.setdefault("DOC_PARSER_DATA_DIR", str(Path.cwd() / "parser-data"))

    sys.path.insert(0, str(Path(__file__).resolve().parent / "sdk"))
    from doc_parser.adapters.base import ParseOptions
    from doc_parser.errors import ParserError
    from doc_parser.exporters.markdown import RENDERER_VERSION
    from doc_parser.plugin import create_plugin

    if trace_file := os.environ.get('RAG_PARSER_TRACE_FILE'):
        try:
            handler = logging.FileHandler(trace_file, encoding='utf-8')
        except OSError:
            pass
        else:
            logger = logging.getLogger('doc_parser')
            logger.addHandler(handler)
            logger.setLevel(logging.INFO)

    plugin = create_plugin(config=settings.config, use_cache=False)
    if settings.check:
        from importlib.metadata import version

        from mineru import parse

        if not callable(parse):
            raise SystemExit("MinerU parser entry point is unavailable")
        print(json.dumps({
            "parser_version": plugin.version,
            "mineru_version": version("mineru"),
            "schema_version": plugin.capabilities()["schema_version"],
            "renderer_version": RENDERER_VERSION,
        }))
        return

    try:
        options = ParseOptions(continuous_tables=settings.continuous_pdf_tables,
                                 normalize_pptx_ocr=settings.pptx_review_preview,
                                 preserve_docx_single_row=settings.preserve_docx_single_row,
                                 preserve_docx_unmarked_rows=settings.preserve_docx_unmarked_rows,
                                 verify_office_content=settings.verify_office_content,
                                 prefer_light_pdf=settings.prefer_light_pdf,
                                 memory_recovery_ocr=settings.memory_recovery_ocr,
                                 verify_table_cells=settings.verify_table_cells,
                                 scan_pdf=settings.scan_pdf, scan_tables=settings.scan_tables, rotate_empty_scan=settings.rotate_empty_scan)
        result, quality = parse_artifact(plugin, sys.stdin.buffer.read(), "document" + settings.suffix,
                                         options, localized_quality=settings.localized_quality,
                                         scan_layout_notices=settings.scan_layout_notices)
        if result.ready_for_indexing is True:
            payload = result.model_dump(mode="json", include={
                "schema_version", "renderer_version", "ready_for_indexing",
                "markdown", "source_sha256", "sources",
            })
        elif ((settings.table_review_preview and is_table_review(result.review_reasons))
              or (settings.prefer_light_pdf and is_pdf_ocr_review(result.review_reasons, allow_unreadable=settings.scan_pdf))
              or (settings.pptx_review_preview and is_pptx_review(result.review_reasons))
              or (quality is not None and result.review_reasons == ['text_quality_review'])):
            payload = result.model_dump(mode="json", include={
                "schema_version", "renderer_version", "ready_for_indexing",
                "markdown", "source_sha256", "sources", "review_reasons",
            })
        else:
            # Keep a sample per reason so many images cannot crowd out a missing formula.
            locations = {}
            source_pages = {item.element_id: item.page for item in result.sources if item.page}
            for reason in result.review_reasons:
                kind, _, location = reason.partition(":")
                if kind in {"pdf_ocr_layout_unstructured", "pdf_ocr_failed", "pdf_page_unreadable"}:
                    location = location.partition(":")[0]
                if kind == "docx_image_review":
                    location = location.removesuffix(":linked_image")
                if kind == "chart_content_missing":
                    location = str(source_pages.get(location, ""))
                if kind in {"image_ocr_low_confidence", "pdf_ocr_low_confidence",
                            "pdf_ocr_text_disagreement", "docx_numbering_review", "table_header_inferred",
                            "image_ocr_layout_review", "pdf_ocr_layout_review", "pdf_ocr_layout_unstructured",
                            "pdf_ocr_failed", "pdf_page_unreadable", "image_content_missing", "docx_math_review",
                            "docx_image_review", "docx_footnote_review", "xlsx_formula_result_missing",
                            "xlsx_formula_result_unverified", "chart_content_missing",
                            "xlsx_number_format_review", "xlsx_cell_error"}:
                    examples = locations.setdefault(kind, [])
                    if len(examples) < 3 and len(location) <= 64:
                        examples.append(location)
            payload = {"code": "QUALITY_REVIEW_REQUIRED", "review_locations": locations}
        if quality is not None:
            payload['publication_quality'] = quality
            if 'sources' in payload:
                payload['review_reasons'] = result.review_reasons
    except ParserError as error:
        payload = {"code": error.code}
    body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    if len(body) > 64 * 1024 * 1024:
        body = b'{"code":"RESULT_TOO_LARGE"}'
    if settings.output == "-":
        sys.stdout.buffer.write(body)
    else:
        Path(settings.output).write_bytes(body)


if __name__ == "__main__":
    main()
