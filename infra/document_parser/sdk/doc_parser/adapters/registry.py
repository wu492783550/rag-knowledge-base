from __future__ import annotations

from doc_parser.adapters.base import DocumentAdapter, PrecheckResult


class AdapterRegistry:
    def __init__(self) -> None:
        self._adapters: list[DocumentAdapter] = []

    def register(self, adapter: DocumentAdapter) -> None:
        self._adapters.append(adapter)

    def resolve(self, path: str, precheck: PrecheckResult) -> DocumentAdapter | None:
        for adapter in self._adapters:
            if adapter.can_handle(path, precheck):
                return adapter
        return None

    def by_name(self, name: str) -> DocumentAdapter | None:
        for adapter in self._adapters:
            if adapter.name == name:
                return adapter
        return None

    def all(self) -> list[DocumentAdapter]:
        return list(self._adapters)


def default_registry() -> AdapterRegistry:
    from doc_parser.adapters.docx import DocxAdapter
    from doc_parser.adapters.pdf_docling import PdfDoclingAdapter
    from doc_parser.adapters.pdf_mineru import PdfMinerUAdapter
    from doc_parser.adapters.pdf_ocr import PdfOcrAdapter
    from doc_parser.adapters.pdf_pymupdf import PdfPymupdfAdapter
    from doc_parser.adapters.pptx import PptxAdapter
    from doc_parser.adapters.unstructured_office import UnstructuredOfficeAdapter
    from doc_parser.adapters.xlsx import XlsxAdapter

    registry = AdapterRegistry()
    for adapter in (
        PdfMinerUAdapter(),
        PdfDoclingAdapter(),
        PdfOcrAdapter(),
        PdfPymupdfAdapter(),
        DocxAdapter(),
        PptxAdapter(),
        XlsxAdapter(),
        UnstructuredOfficeAdapter(),
    ):
        registry.register(adapter)
    return registry
