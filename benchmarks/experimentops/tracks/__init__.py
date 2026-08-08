from __future__ import annotations

from dataclasses import dataclass

from benchmarks.experimentops.schemas import MetricComparison


@dataclass(frozen=True)
class TrackResult:
    name: str
    status: str
    comparisons: tuple[MetricComparison, ...]
    details: dict[str, object]
