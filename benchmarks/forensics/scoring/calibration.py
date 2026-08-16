from __future__ import annotations

from collections.abc import Sequence


def brier_score(probabilities: Sequence[float], outcomes: Sequence[int]) -> float:
    _validate(probabilities, outcomes)
    return sum((probability - outcome) ** 2 for probability, outcome in zip(probabilities, outcomes, strict=True)) / len(outcomes)


def expected_calibration_error(
    probabilities: Sequence[float],
    outcomes: Sequence[int],
    *,
    bins: int = 10,
) -> float:
    _validate(probabilities, outcomes)
    if bins < 1:
        raise ValueError("bins must be positive")
    total = len(probabilities)
    error = 0.0
    for bin_index in range(bins):
        low = bin_index / bins
        high = (bin_index + 1) / bins
        indexes = [
            index
            for index, probability in enumerate(probabilities)
            if low <= probability < high or (bin_index == bins - 1 and probability == 1.0)
        ]
        if not indexes:
            continue
        confidence = sum(probabilities[index] for index in indexes) / len(indexes)
        observed = sum(outcomes[index] for index in indexes) / len(indexes)
        error += len(indexes) / total * abs(confidence - observed)
    return error


def _validate(probabilities: Sequence[float], outcomes: Sequence[int]) -> None:
    if not probabilities or len(probabilities) != len(outcomes):
        raise ValueError("Probabilities and outcomes must have the same non-zero length")
    if any(probability < 0.0 or probability > 1.0 for probability in probabilities):
        raise ValueError("Probabilities must be between zero and one")
    if any(outcome not in {0, 1} for outcome in outcomes):
        raise ValueError("Outcomes must be binary")
