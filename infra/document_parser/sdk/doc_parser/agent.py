from __future__ import annotations

from typing import Any, Callable

from doc_parser.adapters.base import ParseOptions
from doc_parser.plugin import DocParserPlugin
from doc_parser.schema.document import Document, MinerUTier

TOOL_PARSE_DOCUMENT = "parse_document"
TOOL_PRECHECK_DOCUMENT = "precheck_document"


def tool_specs() -> list[dict[str, Any]]:
    """OpenAI / Anthropic compatible tool definitions for host agents."""
    return [
        {
            "type": "function",
            "function": {
                "name": TOOL_PARSE_DOCUMENT,
                "description": (
                    "Parse a local document (PDF/DOCX/PPTX/XLSX) into a structured Document AST. "
                    "Use for extraction only; does not chunk, retrieve, or answer questions."
                ),
                "parameters": {
                    "type": "object",
                    "properties": {
                        "path": {"type": "string", "description": "Absolute or project-relative file path"},
                        "tier": {
                            "type": "string",
                            "enum": ["auto", "flash", "basic", "standard", "advanced"],
                            "description": "MinerU quality tier for PDF; default auto",
                        },
                        "latency_sensitive": {
                            "type": "boolean",
                            "description": "Prefer faster/lower tier when true",
                        },
                        "use_cache": {"type": "boolean", "default": True},
                        "summary_only": {
                            "type": "boolean",
                            "description": "If true, return compact summary instead of full AST",
                            "default": False,
                        },
                    },
                    "required": ["path"],
                },
            },
        },
        {
            "type": "function",
            "function": {
                "name": TOOL_PRECHECK_DOCUMENT,
                "description": "Inspect document format, encryption, page count and suggested parse tier without full parse.",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "path": {"type": "string", "description": "File path to inspect"},
                    },
                    "required": ["path"],
                },
            },
        },
    ]


class DocumentParseAgent:
    """Agent-facing wrapper: expose tools and execute tool calls in-process."""

    def __init__(self, plugin: DocParserPlugin | None = None, **plugin_kwargs: Any) -> None:
        self.plugin = plugin or DocParserPlugin(**plugin_kwargs)

    def tools(self) -> list[dict[str, Any]]:
        return tool_specs()

    def tool_map(self) -> dict[str, Callable[..., Any]]:
        return {
            TOOL_PARSE_DOCUMENT: self.parse_document,
            TOOL_PRECHECK_DOCUMENT: self.precheck_document,
        }

    def handle_tool_call(self, name: str, arguments: dict[str, Any]) -> dict[str, Any]:
        fn = self.tool_map().get(name)
        if fn is None:
            return {"ok": False, "error": f"unknown tool: {name}"}
        try:
            return fn(**arguments)
        except TypeError as exc:
            return {"ok": False, "error": f"bad arguments: {exc}"}
        except Exception as exc:
            return {"ok": False, "error": str(exc)}

    def parse_document(
        self,
        path: str,
        tier: MinerUTier = "auto",
        latency_sensitive: bool = False,
        use_cache: bool = True,
        summary_only: bool = False,
    ) -> dict[str, Any]:
        options = ParseOptions(mineru_tier=tier, latency_sensitive=latency_sensitive)
        doc = self.plugin.parse_path(path, options=options, use_cache=use_cache)
        if summary_only:
            return {"ok": True, "summary": _summarize(doc)}
        return {
            "ok": True,
            "summary": _summarize(doc),
            "ast": self.plugin.to_dict(doc),
        }

    def precheck_document(self, path: str) -> dict[str, Any]:
        return {"ok": True, "precheck": self.plugin.precheck(path)}

    def as_langchain_tools(self) -> list[dict[str, Any]]:
        """Lightweight dict form many agent frameworks can wrap."""
        return [
            {
                "name": TOOL_PARSE_DOCUMENT,
                "description": tool_specs()[0]["function"]["description"],
                "parameters": tool_specs()[0]["function"]["parameters"],
                "callable": self.parse_document,
            },
            {
                "name": TOOL_PRECHECK_DOCUMENT,
                "description": tool_specs()[1]["function"]["description"],
                "parameters": tool_specs()[1]["function"]["parameters"],
                "callable": self.precheck_document,
            },
        ]


def create_agent(**kwargs: Any) -> DocumentParseAgent:
    return DocumentParseAgent(**kwargs)


def _summarize(doc: Document) -> dict[str, Any]:
    texts = []
    for el in doc.elements[:30]:
        t = getattr(el, "text", None)
        if t:
            texts.append(t[:120])
    return {
        "doc_id": doc.doc_id,
        "file_type": doc.source.file_type,
        "schema_version": doc.schema_version,
        "adapter": doc.parse_info.adapter,
        "quality_score": doc.parse_info.quality_score,
        "element_count": len(doc.elements),
        "element_types": sorted({el.type for el in doc.elements}),
        "page_count": doc.metadata.page_count,
        "errors": [e.model_dump() for e in doc.errors],
        "preview": texts[:5],
        "path": doc.source.path,
    }
