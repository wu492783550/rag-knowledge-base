from __future__ import annotations

from doc_parser.infra.config import ParserConfig
from doc_parser.schema.document import MinerUTier

TIER_ORDER = ("flash", "basic", "standard", "advanced")


def next_tier(current: str, config: ParserConfig | None = None) -> MinerUTier | None:
    chain = TIER_ORDER
    if config is not None:
        chain = tuple(config.pdf.tier_chain) or TIER_ORDER
    if current not in chain:
        return None
    idx = chain.index(current)
    if idx + 1 >= len(chain):
        return None
    nxt = chain[idx + 1]
    if nxt not in TIER_ORDER:
        return None
    return nxt  # type: ignore[return-value]
