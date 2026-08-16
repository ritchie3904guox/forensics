from __future__ import annotations

from collections.abc import Hashable, Sequence, Set
from math import log2


def recall_at_k(
    rankings: Sequence[Sequence[Hashable]],
    relevant: Sequence[Set[Hashable]],
    k: int,
) -> float:
    _validate(rankings, relevant, k)
    scores = [len(set(ranking[:k]).intersection(labels)) / len(labels) if labels else 1.0 for ranking, labels in zip(rankings, relevant, strict=True)]
    return sum(scores) / len(scores)


def precision_at_k(
    rankings: Sequence[Sequence[Hashable]],
    relevant: Sequence[Set[Hashable]],
    k: int,
) -> float:
    _validate(rankings, relevant, k)
    scores = [len(set(ranking[:k]).intersection(labels)) / k for ranking, labels in zip(rankings, relevant, strict=True)]
    return sum(scores) / len(scores)


def mean_reciprocal_rank(
    rankings: Sequence[Sequence[Hashable]],
    relevant: Sequence[Set[Hashable]],
) -> float:
    _validate(rankings, relevant, 1)
    scores: list[float] = []
    for ranking, labels in zip(rankings, relevant, strict=True):
        rank = next((index for index, item in enumerate(ranking, start=1) if item in labels), None)
        scores.append(0.0 if rank is None else 1.0 / rank)
    return sum(scores) / len(scores)


def ndcg_at_k(
    rankings: Sequence[Sequence[Hashable]],
    relevant: Sequence[Set[Hashable]],
    k: int,
) -> float:
    _validate(rankings, relevant, k)
    scores: list[float] = []
    for ranking, labels in zip(rankings, relevant, strict=True):
        dcg = sum((1.0 if item in labels else 0.0) / log2(index + 1) for index, item in enumerate(ranking[:k], start=1))
        ideal_count = min(k, len(labels))
        ideal = sum(1.0 / log2(index + 1) for index in range(1, ideal_count + 1))
        scores.append(dcg / ideal if ideal else 1.0)
    return sum(scores) / len(scores)


def _validate(rankings: Sequence[Sequence[Hashable]], relevant: Sequence[Set[Hashable]], k: int) -> None:
    if not rankings or len(rankings) != len(relevant):
        raise ValueError("Rankings and labels must have the same non-zero length")
    if k < 1:
        raise ValueError("k must be positive")
