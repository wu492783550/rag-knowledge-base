"""Transparent retrieval primitives; callers provide their chosen tokenization."""
from collections import Counter, defaultdict
from collections.abc import Sequence
from math import dist, fsum, hypot, isfinite, log


def _validate_vectors(left: Sequence[float], right: Sequence[float]) -> None:
    if not left or len(left) != len(right):
        raise ValueError("Vectors must be non-empty and have equal dimensions.")
    if not all(isfinite(value) for value in [*left, *right]):
        raise ValueError("Vector values must be finite.")


def cosine_similarity(left: Sequence[float], right: Sequence[float]) -> float:
    _validate_vectors(left, right)
    left_norm, right_norm = hypot(*left), hypot(*right)
    if not left_norm or not right_norm:
        raise ValueError("Cosine is undefined for zero vectors.")
    return fsum((x / left_norm) * (y / right_norm) for x, y in zip(left, right, strict=True))


def l2_distance(left: Sequence[float], right: Sequence[float]) -> float:
    _validate_vectors(left, right)
    return dist(left, right)


def bm25_scores(
    query: Sequence[str],
    documents: Sequence[Sequence[str]],
    k1: float = 1.2,
    b: float = 0.75,
) -> list[float]:
    if not isfinite(k1) or k1 < 0 or not isfinite(b) or not 0 <= b <= 1:
        raise ValueError("Invalid BM25 parameters.")
    if not documents:
        return []
    average_length = sum(map(len, documents)) / len(documents)
    if not average_length:
        return [0.0] * len(documents)
    counts = [Counter(document) for document in documents]
    frequency = Counter(term for count in counts for term in count)
    scores = []
    for document, count in zip(documents, counts, strict=True):
        score = 0.0
        for term in set(query):
            tf = count[term]
            if tf:
                idf = log(1 + (len(documents) - frequency[term] + 0.5) / (frequency[term] + 0.5))
                denominator = tf + k1 * (1 - b + b * len(document) / average_length)
                score += idf * tf * (k1 + 1) / denominator
        scores.append(score)
    return scores


def reciprocal_rank_fusion(
    rankings: Sequence[Sequence[str]], k: int = 60
) -> list[tuple[str, float]]:
    if k < 0:
        raise ValueError("RRF k must not be negative.")
    scores: dict[str, float] = defaultdict(float)
    for ranking in rankings:
        for rank, document in enumerate(dict.fromkeys(ranking), 1):
            scores[document] += 1 / (k + rank)
    return sorted(scores.items(), key=lambda item: (-item[1], item[0]))
