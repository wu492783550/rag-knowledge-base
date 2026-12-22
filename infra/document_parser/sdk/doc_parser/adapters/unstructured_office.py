from __future__ import annotations

from pathlib import Path
from typing import Any

from doc_parser.adapters.base import ParseOptions, PrecheckResult, RawDocument
from doc_parser.errors import EngineMissing
from doc_parser.schema.document import (
    DocMetadata,
    HeadingElement,
    ListElement,
    ListItem,
    ListPayload,
    ParagraphElement,
    SourceRef,
    TableCell,
    TableElement,
    TablePayload,
)
from doc_parser.util.html_table import cells_to_markdown
from doc_parser.util.ids import IdSeq
from doc_parser.util.text import clean_text


class UnstructuredOfficeAdapter:
    format = "office"
    name = "unstructured"
    _file_type = "docx"

    def can_handle(self, path: str, precheck: PrecheckResult) -> bool:
        return False  # only used via fallback plan

    def quality_hint(self) -> dict[str, Any]:
        return {"implemented": True, "role": "office_fallback"}

    def parse(self, path: str, options: ParseOptions) -> RawDocument:
        try:
            from unstructured.partition.auto import partition
        except ImportError as exc:
            raise EngineMissing("unstructured") from exc

        elements = partition(filename=path)
        ids = IdSeq()
        out = []
        path_stack: list[str] = []
        parent_id = None
        for i, el in enumerate(elements):
            category = getattr(el, "category", "") or el.__class__.__name__
            text = clean_text(str(getattr(el, "text", "") or ""))
            ref = SourceRef(adapter=self.name, block_id=str(i))
            if category in {"Title", "Header"} and text:
                level = 1
                eid = ids.next()
                path_stack = [text]
                parent_id = eid
                out.append(HeadingElement(id=eid, text=text, level=level, path=list(path_stack), source_ref=ref))
            elif category == "Table":
                html = ""
                meta = getattr(el, "metadata", None)
                if meta is not None:
                    html = getattr(meta, "text_as_html", "") or ""
                if html:
                    from doc_parser.util.html_table import html_table_to_payload

                    payload = html_table_to_payload(html)
                else:
                    payload = TablePayload(rows=[[TableCell(text=text)]])
                payload.markdown = cells_to_markdown(payload)
                out.append(
                    TableElement(id=ids.next(), table=payload, parent_id=parent_id, path=list(path_stack), source_ref=ref)
                )
            elif category in {"ListItem"} and text:
                out.append(
                    ListElement(
                        id=ids.next(),
                        list=ListPayload(items=[ListItem(text=text)]),
                        parent_id=parent_id,
                        path=list(path_stack),
                        source_ref=ref,
                    )
                )
            elif text:
                out.append(
                    ParagraphElement(
                        id=ids.next(),
                        text=text,
                        parent_id=parent_id,
                        path=list(path_stack),
                        source_ref=ref,
                    )
                )
        return RawDocument(
            adapter=self.name,
            parser_version="unstructured",
            elements=out,
            metadata=DocMetadata(title=Path(path).stem),
        )
