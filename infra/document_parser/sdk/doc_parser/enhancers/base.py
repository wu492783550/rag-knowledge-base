from __future__ import annotations

from typing import Any, Protocol

from doc_parser.adapters.base import ParseOptions, PrecheckResult, RawDocument


class Enhancer(Protocol):
    name: str

    def enabled(self, precheck: PrecheckResult, options: ParseOptions) -> bool: ...

    def apply(self, doc: RawDocument, ctx: dict[str, Any] | None = None) -> RawDocument: ...
