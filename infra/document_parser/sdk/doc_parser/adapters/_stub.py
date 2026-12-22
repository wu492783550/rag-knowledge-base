from __future__ import annotations

from typing import Any

from doc_parser.adapters.base import ParseOptions, PrecheckResult, RawDocument


class StubAdapter:
    format: str
    name: str
    _file_type: str

    def can_handle(self, path: str, precheck: PrecheckResult) -> bool:
        if precheck.file_type != "unknown":
            return precheck.file_type == self._file_type
        return path.lower().endswith(self._suffixes())

    def parse(self, path: str, options: ParseOptions) -> RawDocument:
        raise NotImplementedError(f"{self.name} parse is not implemented yet")

    def quality_hint(self) -> dict[str, Any]:
        return {"implemented": False}

    def _suffixes(self) -> tuple[str, ...]:
        return (f".{self._file_type}",)
