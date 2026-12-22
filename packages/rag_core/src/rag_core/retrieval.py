"""Composable retrieval. Storage, authorization and model clients belong to the host."""
from collections import Counter
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import Literal

Mode = Literal['keyword', 'dense', 'hybrid']


@dataclass(frozen=True)
class Candidate:
    chunk_id: str
    generation_id: str
    score: float


Ranking = Sequence[Candidate]
Retriever = Callable[[str, int], Ranking]
Fusion = Callable[[Ranking, Ranking, int], Ranking]


class Unavailable(Exception):
    """Only recoverable provider errors can trigger an explicit fallback."""


class MissingRanker(Unavailable):
    """Legacy ad hoc searches tolerate a missing reranker but not provider errors."""


def reciprocal_rank(dense, keyword, limit):
    scores = Counter()
    for ranking in (dense, keyword):
        for rank, key in enumerate(dict.fromkeys(ranking), 1):
            scores[key] += 1 / (60 + rank)
    return scores.most_common(limit)


def rrf(dense: Ranking, keyword: Ranking, limit: int) -> Ranking:
    def keys(rows):
        return [(r.chunk_id, r.generation_id) for r in rows]

    return [Candidate(*key, score) for key, score in
            reciprocal_rank(keys(dense), keys(keyword), limit)]


def weighted_rrf(dense, keyword, limit, *, weight):
    scores = Counter()
    for ranking, share in ((dense, weight), (keyword, 1 - weight)):
        if share <= 0:
            continue
        keys = dict.fromkeys((r.chunk_id, r.generation_id) for r in ranking)
        for rank, key in enumerate(keys, 1):
            scores[key] += share * 61 / (60 + rank)
    return [Candidate(*key, score) for key, score in scores.most_common(limit)]


@dataclass(frozen=True)
class Pipeline:
    dense: Retriever
    keyword: Retriever
    authorize: Callable[[Ranking], dict[tuple[str, str], dict]]
    rerank: Callable[[str, list[dict]], list[dict]]
    fusion: Fusion = rrf

    def run(self, query: str, mode: Mode, limit: int, rerank: bool, fallback: bool | None,
            trace) -> list[dict]:
        if mode not in ('dense', 'keyword', 'hybrid'):
            raise ValueError('Unknown retrieval mode')
        count = max(32, limit * 4)
        dense: Ranking = ()
        keyword: Ranking = ()
        if mode in ('dense', 'hybrid'):
            try:
                dense = self.dense(query, count)
                trace.dense = 'applied'
            except Unavailable:
                trace.dense = 'unavailable'
                if mode != 'hybrid' or fallback is not True:
                    raise
                mode = trace.effective_mode = 'keyword'
        if mode in ('keyword', 'hybrid'):
            keyword = self.keyword(query, count)
            trace.keyword = 'applied'

        # Discard stale candidates before fusion so they cannot consume the top-k budget.
        visible = self.authorize([*dense, *keyword])

        def valid(rows):
            return [r for r in rows if (r.chunk_id, r.generation_id) in visible]

        trace.fusion = mode == 'hybrid'
        size = min(40, count) if rerank else limit
        if mode == 'dense':
            ranked = valid(dense)[:size]
        else:
            fusion = self.fusion if mode == 'hybrid' else rrf
            ranked = fusion(valid(dense), valid(keyword), size)
        hits = [dict(visible[r.chunk_id, r.generation_id], score=r.score)
                for r in valid(ranked)[:size]]
        if not rerank or not hits:
            return hits[:limit]
        allowed = {(h['chunk_id'], h['generation_id']) for h in hits}
        try:
            ordered = self.rerank(query, [dict(h) for h in hits])
            trace.rerank_status = 'applied'
        except Unavailable as exc:
            trace.rerank_status = 'unavailable'
            if fallback is False or (fallback is None and not isinstance(exc, MissingRanker)):
                raise
            ordered = hits
        # A ranker may change order and scores only. Refresh content after remote I/O.
        selected = [Candidate(h['chunk_id'], h['generation_id'], h['score']) for h in ordered
                    if (h['chunk_id'], h['generation_id']) in allowed]
        current = self.authorize(selected)
        return [dict(current[r.chunk_id, r.generation_id], score=r.score)
                for r in selected if (r.chunk_id, r.generation_id) in current][:limit]
