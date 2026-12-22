from __future__ import annotations

from typing import Any

from doc_parser.adapters.base import ParseOptions, PrecheckResult, RawDocument
from doc_parser.errors import ParserError
from doc_parser.schema.document import DocMetadata, ParagraphElement, SourceRef


class PdfOcrAdapter:
    format = "pdf"
    name = "pdf_ocr"

    def can_handle(self, path: str, precheck: PrecheckResult) -> bool:
        return precheck.file_type == 'pdf'

    def quality_hint(self) -> dict[str, Any]:
        return {'implemented': True, 'role': 'local_ocr_fallback'}

    def parse(self, path: str, options: ParseOptions) -> RawDocument:
        import fitz
        from doc_parser.ocr.pdf import supplement_pdf_pages
        from doc_parser.adapters.pdf_pymupdf_util import page_geometry
        raw = RawDocument(adapter=self.name, parser_version='local-ocr-v1', page_geometry=page_geometry(path))
        with fitz.open(path) as pdf:
            raw.metadata = DocMetadata(page_count=len(pdf))
            for i, page in enumerate(pdf):
                text = page.get_text().strip()
                if text:
                    raw.elements.append(ParagraphElement(id=f'native-{i+1}', page=i+1, text=text,
                        bbox=list(page.rect), source_ref=SourceRef(adapter='pdf_native_text', block_id=f'page:{i+1}')))
        raw = supplement_pdf_pages(raw, path, options)
        if not raw.elements:
            raise ParserError('EMPTY_EXTRACT', 'No extractable text from PDF or OCR')
        return raw
