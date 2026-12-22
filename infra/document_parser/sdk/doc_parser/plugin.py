from __future__ import annotations

from importlib.metadata import entry_points
from pathlib import Path
from typing import Any, Protocol, runtime_checkable

from doc_parser.adapters.base import ParseOptions
from doc_parser.client import DocParser
from doc_parser.infra.config import ParserConfig
from doc_parser.schema.document import Document
from doc_parser.schema.version import SCHEMA_VERSION
from doc_parser.exporters import ChunkingDocument

PLUGIN_GROUP = "doc_parser.plugins"


@runtime_checkable
class DocumentParsePlugin(Protocol):
    """Host projects load this protocol as a plugin (not HTTP)."""

    name: str
    version: str

    def capabilities(self) -> dict[str, Any]: ...

    def parse_path(self, path: str, **kwargs: Any) -> Document: ...

    def parse_bytes(self, data: bytes, filename: str, **kwargs: Any) -> Document: ...

    def precheck(self, path: str) -> dict[str, Any]: ...


class DocParserPlugin:
    """Built-in plugin implementation registered via entry point `doc_parser`."""

    name = "doc_parser"
    version = "0.1.0"

    def __init__(
        self,
        config: ParserConfig | str | Path | None = None,
        *,
        use_cache: bool = True,
        options: ParseOptions | None = None,
    ) -> None:
        self._parser = DocParser(config, use_cache=use_cache, options=options)

    def capabilities(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "version": self.version,
            "schema_version": SCHEMA_VERSION,
            "formats": ["pdf", "docx", "pptx", "xlsx"],
            "output": "document_ast_json",
            "additional_outputs": ["structured_markdown", "chunking_document_json"],
            "scope": "parse_only",  # no chunk / retrieve / qa
            "pdf_primary": "mineru",
            "integration": ["plugin", "agent_tool"],
        }

    def parse_path(self, path: str, **kwargs: Any) -> Document:
        options = kwargs.get("options")
        use_cache = kwargs.get("use_cache")
        return self._parser.parse(path, options=options, use_cache=use_cache)

    def parse_bytes(self, data: bytes, filename: str, **kwargs: Any) -> Document:
        options = kwargs.get("options")
        use_cache = kwargs.get("use_cache")
        return self._parser.parse_bytes(data, filename, options=options, use_cache=use_cache)

    def precheck(self, path: str) -> dict[str, Any]:
        return self._parser.precheck(path)

    def parse_for_chunking(self, path: str, **kwargs: Any) -> ChunkingDocument:
        return self._parser.parse_for_chunking(path, **kwargs)

    def parse_bytes_for_chunking(self, data: bytes, filename: str, **kwargs: Any) -> ChunkingDocument:
        return self._parser.parse_bytes_for_chunking(data, filename, **kwargs)

    def to_dict(self, doc: Document) -> dict[str, Any]:
        return self._parser.to_dict(doc)


def create_plugin(**kwargs: Any) -> DocParserPlugin:
    """Factory for entry_points / host plugin loaders."""
    return DocParserPlugin(**kwargs)


def discover_plugins(group: str = PLUGIN_GROUP) -> dict[str, DocumentParsePlugin]:
    """Discover installed parse plugins via packaging entry points."""
    found: dict[str, DocumentParsePlugin] = {}
    eps = entry_points()
    selected = eps.select(group=group) if hasattr(eps, "select") else eps.get(group, [])  # type: ignore[arg-type]
    for ep in selected:
        obj = ep.load()
        plugin = obj() if callable(obj) and not isinstance(obj, DocumentParsePlugin) else obj
        if isinstance(plugin, DocumentParsePlugin) or hasattr(plugin, "parse_path"):
            found[getattr(plugin, "name", ep.name)] = plugin  # type: ignore[assignment]
    if "doc_parser" not in found:
        found["doc_parser"] = DocParserPlugin()
    return found


def get_plugin(name: str = "doc_parser", **kwargs: Any) -> DocumentParsePlugin:
    plugins = discover_plugins()
    if name in plugins and not kwargs:
        return plugins[name]
    if name == "doc_parser":
        return DocParserPlugin(**kwargs)
    raise KeyError(f"plugin not found: {name}; available={list(plugins)}")
