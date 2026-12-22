from __future__ import annotations

from typing import Any

from doc_parser.adapters.base import ParseOptions, PrecheckResult, RawDocument
from doc_parser.errors import EngineMissing, ParserError


class PdfDoclingAdapter:
    format = "pdf"
    name = "pdf_docling"
    _file_type = "pdf"

    def can_handle(self, path: str, precheck: PrecheckResult) -> bool:
        return False

    def quality_hint(self) -> dict[str, Any]:
        return {"implemented": True, "role": "optional_fallback"}

    def parse(self, path: str, options: ParseOptions) -> RawDocument:
        try:
            from docling.document_converter import DocumentConverter
        except ImportError as exc:
            raise EngineMissing("docling") from exc
        try:
            conv = DocumentConverter()
            result = conv.convert(path)
            md = result.document.export_to_markdown()
        except Exception as exc:
            raise ParserError("ENGINE_FAILED", str(exc)) from exc
        from doc_parser.adapters.mineru_map import map_content_list
        from pathlib import Path

        items = [{"type": "text", "text": md, "page_idx": 0}]
        raw = map_content_list(items, parser_version="docling")
        raw.adapter = self.name
        return raw
