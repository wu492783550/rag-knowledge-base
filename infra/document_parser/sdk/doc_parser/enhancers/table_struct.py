from __future__ import annotations

from typing import Any

from doc_parser.adapters.base import ParseOptions, PrecheckResult, RawDocument
from doc_parser.schema.document import TableElement
from doc_parser.util.html_table import cells_to_markdown


class TableStructEnhancer:
    name = "table_struct"

    def enabled(self, precheck: PrecheckResult, options: ParseOptions) -> bool:
        return True

    def apply(self, doc: RawDocument, ctx: dict[str, Any] | None = None) -> RawDocument:
        for el in doc.elements:
            if isinstance(el, TableElement):
                if not el.table.markdown:
                    el.table.markdown = cells_to_markdown(el.table)
                # Empty header cells may contain images awaiting OCR. Never
                # promote a data row or change the native cell coordinates.
        return doc
