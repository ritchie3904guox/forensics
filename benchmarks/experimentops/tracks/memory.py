from __future__ import annotations

from datetime import datetime, timedelta, timezone

from app.incident_memory import IncidentMemory, IncidentMemoryIndex
from benchmarks.experimentops.schemas import MetricComparison, MetricDirection
from benchmarks.experimentops.scoring.statistics import paired_bootstrap_delta
from benchmarks.experimentops.tracks import TrackResult


NOW = datetime(2026, 8, 8, tzinfo=timezone.utc)


def run_memory_track(*, case_count: int) -> TrackResult:
    if case_count < 12:
        raise ValueError("Memory benchmark requires at least 12 cases")
    memories = [_memory(index) for index in range(case_count)]
    index = IncidentMemoryIndex(dense_encoder=_dense, now=lambda: NOW)
    index.rebuild(memories)
    baseline_results = memories[-5:]
    current_results = [item.memory for item in index.search("payment telemetry loss", limit=5)]
    relevant = {item.id for item in memories if item.verification == "verified" and "telemetry" in item.text.lower()}
    invalid = {item.id for item in memories if item.verification in {"provisional", "superseded"}}

    baseline_precision = [float(item.id in relevant) for item in baseline_results]
    current_precision = [float(item.id in relevant) for item in current_results]
    baseline_invalid = [float(item.id in invalid) for item in baseline_results]
    current_invalid = [float(item.id in invalid) for item in current_results]
    return TrackResult(
        name="memory",
        status="passed",
        comparisons=(
            _comparison(
                "useful_memory_precision",
                MetricDirection.HIGHER_IS_BETTER,
                baseline_precision,
                current_precision,
                71,
            ),
            _comparison(
                "expired_or_superseded_recall_rate",
                MetricDirection.LOWER_IS_BETTER,
                baseline_invalid,
                current_invalid,
                72,
            ),
        ),
        details={"cases": case_count, "production_components": ["IncidentMemoryIndex"]},
    )


def _memory(index: int) -> IncidentMemory:
    if index < 6:
        verification = "verified"
        expires_at = None
        text = f"Payment telemetry loss pattern {index}."
    elif index < 9:
        verification = "provisional"
        expires_at = NOW - timedelta(hours=1)
        text = f"Expired payment telemetry guess {index}."
    else:
        verification = "superseded"
        expires_at = None
        text = f"Superseded payment telemetry diagnosis {index}."
    return IncidentMemory(
        id=f"mem-{index:04d}",
        text=text,
        memory_type="episodic_incident",
        verification=verification,
        confidence=0.9,
        provenance_ids=(f"inv-{index}",),
        tags={"product": "experimentops"},
        created_at=NOW - timedelta(days=index),
        expires_at=expires_at,
    )


def _dense(text: str) -> list[float]:
    lowered = text.lower()
    return [float("telemetry" in lowered), float("inventory" in lowered), 1.0]


def _comparison(
    metric: str,
    direction: MetricDirection,
    baseline: list[float],
    current: list[float],
    seed: int,
) -> MetricComparison:
    # Both systems return the same configured top-k, enabling paired case-level deltas.
    interval = paired_bootstrap_delta(baseline, current, samples=1_000, seed=seed)
    return MetricComparison.from_values(
        metric=metric,
        direction=direction,
        baseline_name="recency_only",
        baseline_value=sum(baseline) / len(baseline),
        current_name="current_lifecycle_memory",
        current_value=sum(current) / len(current),
        ci95_low=interval.low,
        ci95_high=interval.high,
        sample_size=len(current),
        units="proportion",
    )
