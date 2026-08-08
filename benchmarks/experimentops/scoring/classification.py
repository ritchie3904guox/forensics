from __future__ import annotations

from collections.abc import Hashable, Sequence, Set


def accuracy(expected: Sequence[Hashable], predicted: Sequence[Hashable]) -> float:
    _same_non_empty_length(expected, predicted)
    return sum(left == right for left, right in zip(expected, predicted, strict=True)) / len(expected)


def macro_f1(expected: Sequence[Hashable], predicted: Sequence[Hashable]) -> float:
    _same_non_empty_length(expected, predicted)
    labels = sorted(set(expected) | set(predicted), key=str)
    scores: list[float] = []
    for label in labels:
        true_positive = sum(left == label and right == label for left, right in zip(expected, predicted, strict=True))
        false_positive = sum(left != label and right == label for left, right in zip(expected, predicted, strict=True))
        false_negative = sum(left == label and right != label for left, right in zip(expected, predicted, strict=True))
        precision = _safe_ratio(true_positive, true_positive + false_positive)
        recall = _safe_ratio(true_positive, true_positive + false_negative)
        scores.append(_f1(precision, recall))
    return sum(scores) / len(scores)


def precision_recall_f1(expected: Set[Hashable], predicted: Set[Hashable]) -> tuple[float, float, float]:
    intersection = len(expected.intersection(predicted))
    precision = _safe_ratio(intersection, len(predicted))
    recall = _safe_ratio(intersection, len(expected))
    return precision, recall, _f1(precision, recall)


def _same_non_empty_length(expected: Sequence[Hashable], predicted: Sequence[Hashable]) -> None:
    if not expected or len(expected) != len(predicted):
        raise ValueError("Expected and predicted must have the same non-zero length")


def _safe_ratio(numerator: int, denominator: int) -> float:
    return numerator / denominator if denominator else 0.0


def _f1(precision: float, recall: float) -> float:
    return 2 * precision * recall / (precision + recall) if precision + recall else 0.0
