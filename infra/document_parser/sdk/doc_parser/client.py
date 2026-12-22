from __future__ import annotations

import tempfile
from pathlib import Path
from typing import Any

from doc_parser.adapters.base import ParseOptions
from doc_parser.infra.config import ParserConfig, default_config, load_config
from doc_parser.orchestrator.pipeline import parse_file
from doc_parser.precheck.detector import precheck
from doc_parser.schema.document import Document
from doc_parser.schema.version import SCHEMA_VERSION
from doc_parser.exporters import ChunkingDocument, to_chunking_document
from doc_parser.infra.storage import temporary_directory


class DocParser:
    """Stable library facade for embedding into other services."""

    def __init__(
        self,
        config: ParserConfig | str | Path | None = None,
        *,
        use_cache: bool = True,
        options: ParseOptions | None = None,
    ) -> None:
        if isinstance(config, (str, Path)):
            self.config = load_config(config)
        elif config is None:
            self.config = default_config()
        else:
            self.config = config
        self.use_cache = use_cache
        self.default_options = options or ParseOptions()

    def parse(
        self,
        path: str | Path,
        *,
        options: ParseOptions | None = None,
        use_cache: bool | None = None,
    ) -> Document:
        opts = options or self.default_options
        return parse_file(
            str(path),
            options=opts,
            config=self.config,
            use_cache=self.use_cache if use_cache is None else use_cache,
        )

    def parse_bytes(
        self,
        data: bytes,
        filename: str,
        *,
        options: ParseOptions | None = None,
        use_cache: bool | None = None,
    ) -> Document:
        suffix = Path(filename).suffix or ".bin"
        with tempfile.NamedTemporaryFile(delete=False, suffix=suffix, dir=temporary_directory()) as tmp:
            tmp.write(data)
            path = tmp.name
        try:
            return self.parse(path, options=options, use_cache=use_cache)
        finally:
            Path(path).unlink(missing_ok=True)

    def precheck(self, path: str | Path) -> dict[str, Any]:
        opts = self.default_options
        return precheck(str(path), opts).model_dump()

    def parse_for_chunking(self, path: str | Path, *, allow_review: bool = False, **kwargs: Any) -> ChunkingDocument:
        options = kwargs.get('options') or self.default_options
        return to_chunking_document(self.parse(path, **kwargs), allow_review=allow_review,
                                    continuous_tables=options.continuous_tables)

    def parse_bytes_for_chunking(self, data: bytes, filename: str, *, allow_review: bool = False,
                                 **kwargs: Any) -> ChunkingDocument:
        options = kwargs.get('options') or self.default_options
        return to_chunking_document(
            self.parse_bytes(data, filename, **kwargs), source_name=Path(filename).name,
            allow_review=allow_review, continuous_tables=options.continuous_tables,
        )

    @staticmethod
    def to_markdown(doc: Document) -> str:
        return to_chunking_document(doc).markdown

    @staticmethod
    def to_dict(doc: Document) -> dict[str, Any]:
        return doc.model_dump(mode="json", by_alias=True)

    @staticmethod
    def to_json(doc: Document, *, indent: int | None = 2) -> str:
        return doc.model_dump_json(indent=indent, by_alias=True)

    @staticmethod
    def from_dict(data: dict[str, Any]) -> Document:
        return Document.model_validate(data)

    @staticmethod
    def schema_version() -> str:
        return SCHEMA_VERSION
