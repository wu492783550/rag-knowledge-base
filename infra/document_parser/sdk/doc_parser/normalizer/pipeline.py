from __future__ import annotations

from doc_parser.adapters.base import RawDocument
from doc_parser.normalizer import encoding, links
from doc_parser.normalizer import continued_tables


def normalize(raw: RawDocument) -> RawDocument:
    raw = encoding.apply(raw)
    # Adapter order is authoritative, including columns and interleaved tables.
    # Heuristic sorting/deletion/merging loses content and source boundaries.
    raw = links.apply(raw)
    raw = continued_tables.apply(raw)
    return raw
