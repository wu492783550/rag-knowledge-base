from types import SimpleNamespace

import pytest

from rag_core.retrieval import Candidate, Pipeline, Unavailable

A = Candidate('a', 'current', 0.9)
B = Candidate('b', 'current', 0.8)
OLD = Candidate('a', 'old', 1.0)


def visible(rows):
    return {(r.chunk_id, r.generation_id): dict(chunk_id=r.chunk_id,
            generation_id=r.generation_id, text='verified') for r in rows if r != OLD}


def forbidden(*args):
    pytest.fail('unexpected stage')


def test_replacement_fusion_only_receives_current_candidates():
    def fusion(dense, keyword, limit):
        assert list(dense) == [A] and list(keyword) == [B]
        return [OLD, B, A]

    pipe = Pipeline(lambda *_: [OLD, A], lambda *_: [B], visible, forbidden, fusion)
    trace = SimpleNamespace()
    hits = pipe.run('query', 'hybrid', 1, False, False, trace)
    assert trace.fusion and [h['chunk_id'] for h in hits] == ['b']


def test_recheck_after_ranker_removes_revoked_and_reloads_text():
    revoked = set()

    def authorize(rows):
        return visible([r for r in rows if r.chunk_id not in revoked])

    def rerank(query, hits):
        revoked.add('a')
        return [dict(h, text='changed') for h in hits]

    pipe = Pipeline(lambda *_: [A, B], forbidden, authorize, rerank)
    hits = pipe.run('query', 'dense', 2, True, False, SimpleNamespace())
    assert [(h['chunk_id'], h['text']) for h in hits] == [('b', 'verified')]


def test_fallback_requires_explicit_policy():
    def offline(*args):
        raise Unavailable

    pipe = Pipeline(offline, lambda *_: [A], visible, forbidden)
    with pytest.raises(Unavailable):
        pipe.run('q', 'hybrid', 1, False, False, SimpleNamespace())
    trace = SimpleNamespace()
    assert pipe.run('q', 'hybrid', 1, False, True, trace)
    assert trace.effective_mode == 'keyword' and not trace.fusion
