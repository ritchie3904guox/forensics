from __future__ import annotations

from collections.abc import Mapping, Sequence


def pass_to_k(outcomes_by_case: Mapping[str, Sequence[bool]], k: int) -> float:
    if not outcomes_by_case:
        raise ValueError("At least one case is required")
    if k < 1:
        raise ValueError("k must be positive")
    if any(len(outcomes) < k for outcomes in outcomes_by_case.values()):
        raise ValueError("Every case must have at least k trials")
    return sum(all(outcomes[:k]) for outcomes in outcomes_by_case.values()) / len(outcomes_by_case)


def percentile_summary(values: Sequence[float]) -> dict[str, float]:
    if not values:
        raise ValueError("At least one value is required")
    ordered = sorted(float(value) for value in values)
    return {
        "mean": sum(ordered) / len(ordered),
        "median": _percentile(ordered, 0.5),
        "p95": _percentile(ordered, 0.95),
    }


def _percentile(ordered: Sequence[float], quantile: float) -> float:
    position = (len(ordered) - 1) * quantile
    lower = int(position)
    upper = min(lower + 1, len(ordered) - 1)
    fraction = position - lower
    return ordered[lower] + (ordered[upper] - ordered[lower]) * fraction
