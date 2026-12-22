"""Document parser for host apps via plugin or agent tools (in-process, not HTTP-first).

Plugin::

    from doc_parser import get_plugin
    plugin = get_plugin()
    doc = plugin.parse_path("a.pdf")

Agent::

    from doc_parser import DocumentParseAgent
    agent = DocumentParseAgent()
    tools = agent.tools()                 # register into your LLM agent
    result = agent.handle_tool_call("parse_document", {"path": "a.pdf", "summary_only": True})
"""

from doc_parser.adapters.base import ParseOptions, PrecheckResult
from doc_parser.agent import DocumentParseAgent, create_agent, tool_specs
from doc_parser.client import DocParser
from doc_parser.errors import EngineMissing, ParserError
from doc_parser.infra.config import ParserConfig, default_config, load_config
from doc_parser.orchestrator.pipeline import parse_file
from doc_parser.plugin import (
    DocParserPlugin,
    DocumentParsePlugin,
    create_plugin,
    discover_plugins,
    get_plugin,
)
from doc_parser.schema.document import Document
from doc_parser.schema.version import SCHEMA_VERSION
from doc_parser.exporters import ChunkingDocument, MarkdownSource, to_chunking_document

__all__ = [
    "ChunkingDocument",
    "MarkdownSource",
    "to_chunking_document",
    "DocParser",
    "DocParserPlugin",
    "Document",
    "DocumentParseAgent",
    "DocumentParsePlugin",
    "EngineMissing",
    "ParseOptions",
    "ParserConfig",
    "ParserError",
    "PrecheckResult",
    "SCHEMA_VERSION",
    "create_agent",
    "create_plugin",
    "default_config",
    "discover_plugins",
    "get_plugin",
    "load_config",
    "parse_file",
    "tool_specs",
]

__version__ = "0.1.0"
