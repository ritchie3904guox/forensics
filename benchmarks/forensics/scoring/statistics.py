from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from math import sqrt
from random import Random


@dataclass(frozen=True)
class ConfidenceInterval:
    point: float
    low: float
    high: float


def wilson_interval(successes: int, total: int, *, z: float = 1.959963984540054) -> tuple[float, float]:
    if total < 1 or successes < 0 or successes > total:
        raise ValueError("successes must be between zero and a positive total")
    proportion = successes / total
    denominator = 1 + z**2 / total
    centre = (proportion + z**2 / (2 * total)) / denominator
    margin = z * sqrt((proportion * (1 - proportion) + z**2 / (4 * total)) / total) / denominator
    return max(0.0, centre - margin), min(1.0, centre + margin)


def paired_bootstrap_delta(
    baseline: Sequence[float],
    current: Sequence[float],
    *,
    samples: int,
    seed: int,
) -> ConfidenceInterval:
    if not baseline or len(baseline) != len(current):
        raise ValueError("Paired samples must have the same non-zero length")
    if samples < 100:
        raise ValueError("At least 100 bootstrap samples are required")
    deltas = [right - left for left, right in zip(baseline, current, strict=True)]
    point = sum(deltas) / len(deltas)
    rng = Random(seed)
    bootstrapped = sorted(
        sum(deltas[rng.randrange(len(deltas))] for _ in deltas) / len(deltas)
        for _ in range(samples)
    )
    return ConfidenceInterval(
        point=point,
        low=_quantile(bootstrapped, 0.025),
        high=_quantile(bootstrapped, 0.975),
    )


def _quantile(values: Sequence[float], quantile: float) -> float:
    position = (len(values) - 1) * quantile
    lower = int(position)
    upper = min(lower + 1, len(values) - 1)
    fraction = position - lower
    return values[lower] + (values[upper] - values[lower]) * fraction
