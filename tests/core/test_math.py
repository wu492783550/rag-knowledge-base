import pytest

from rag_core.math import bm25_scores, cosine_similarity, l2_distance, reciprocal_rank_fusion


def test_cosine_ignores_magnitude_but_l2_does_not():
    assert cosine_similarity([3, 4], [0, 5]) == pytest.approx(0.8)
    assert cosine_similarity([6, 8], [0, 5]) == pytest.approx(0.8)
    assert l2_distance([3, 4], [0, 0]) == pytest.approx(5.0)


@pytest.mark.parametrize("left,right", [
    ([], []), ([1], [1, 2]), ([float("nan")], [1]), ([1], [float("inf")]),
])
def test_invalid_vectors_are_rejected(left, right):
    with pytest.raises(ValueError):
        cosine_similarity(left, right)
    with pytest.raises(ValueError):
        l2_distance(left, right)


def test_zero_vector_has_no_cosine():
    with pytest.raises(ValueError):
        cosine_similarity([0, 0], [1, 0])


def test_bm25_matches_hand_calculated_score_and_ignores_duplicate_query_terms():
    documents = [["vpn", "连接"], ["vpn", "vpn", "vpn"], ["报销"]]
    scores = bm25_scores(["vpn"], documents)
    assert scores[0] == pytest.approx(0.4700036292)
    assert scores[1] > scores[0]
    assert scores[2] == 0
    assert bm25_scores(["vpn", "vpn"], documents) == scores
    assert bm25_scores(["missing"], documents) == [0, 0, 0]
    assert bm25_scores(["vpn"], []) == []


def test_rrf_combines_ranks_without_double_counting_one_list():
    ranking = reciprocal_rank_fusion([["x", "y", "y"], ["y", "z"]])
    assert [doc for doc, score in ranking] == ["y", "x", "z"]
    assert ranking[0][1] == pytest.approx(0.03252247488)
    assert reciprocal_rank_fusion([]) == []
