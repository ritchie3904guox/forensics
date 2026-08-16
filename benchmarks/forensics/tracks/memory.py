from __future__ import annotations

from datetime import datetime, timedelta, timezone

from app.incident_memory import IncidentMemory, IncidentMemoryIndex
from benchmarks.forensics.schemas import MetricComparison, MetricDirection
from benchmarks.forensics.scoring.statistics import paired_bootstrap_delta
from benchmarks.forensics.tracks import TrackResult


NOW = datetime(2026, 8, 8, tzinfo=timezone.utc)
_FAMILIES = ("telemetry", "inventory", "allocation", "android", "channel")


def run_memory_track(*, case_count: int) -> TrackResult:
    if case_count < 12:
        raise ValueError("Memory benchmark requires at least 12 cases")
    memories = _memories(max(case_count, 30))
    index = IncidentMemoryIndex(dense_encoder=_dense, now=lambda: NOW)
    index.rebuild(memories)
    queries = [
        (family, query)
        for family, variants in {
            "telemetry": ("payment telemetry loss", "tracking events missing", "instrumentation delivery failure", "missing payment events", "telemetry reporting incident"),
            "inventory": ("promotion inventory depleted", "stockout conversion incident", "campaign units unavailable", "sold out experiment variant", "inventory exhaustion"),
            "allocation": ("sample ratio mismatch", "experiment allocation imbalance", "traffic split drift", "unexpected cohort sizes", "srm allocation incident"),
            "android": ("android payment release", "mobile checkout regression", "android rollout payment loss", "checkout failed on android", "app release conversion incident"),
            "channel": ("acquisition channel mix", "traffic source distribution shift", "low conversion channel share", "marketing mix drift", "channel composition incident"),
        }.items()
        for query in variants
    ]
    baseline_precision: list[float] = []
    current_precision: list[float] = []
    baseline_recall: list[float] = []
    current_recall: list[float] = []
    baseline_mrr: list[float] = []
    current_mrr: list[float] = []
    baseline_invalid: list[float] = []
    current_invalid: list[float] = []
    case_rows: list[dict[str, object]] = []

    for family, query in queries:
        relevant = {item.id for item in memories if item.verification == "verified" and item.tags.get("family") == family}
        invalid = {item.id for item in memories if item.verification in {"provisional", "superseded"}}
        baseline_ids = [item.id for item in sorted(memories, key=lambda item: item.created_at, reverse=True)[:5]]
        current_ids = [item.memory.id for item in index.search(query, limit=5)]
        baseline_precision.append(_precision(baseline_ids, relevant, 5))
        current_precision.append(_precision(current_ids, relevant, 5))
        baseline_recall.append(_recall(baseline_ids, relevant, 5))
        current_recall.append(_recall(current_ids, relevant, 5))
        baseline_mrr.append(_mrr(baseline_ids, relevant))
        current_mrr.append(_mrr(current_ids, relevant))
        baseline_invalid.append(float(bool(set(baseline_ids).intersection(invalid))))
        current_invalid.append(float(bool(set(current_ids).intersection(invalid))))
        case_rows.append({"family": family, "query": query, "relevant": sorted(relevant), "top_5": current_ids})

    return TrackResult(
        name="memory",
        status="passed",
        comparisons=(
            _comparison("useful_memory_precision", MetricDirection.HIGHER_IS_BETTER, baseline_precision, current_precision, 71),
            _comparison("memory_recall_at_5", MetricDirection.HIGHER_IS_BETTER, baseline_recall, current_recall, 72),
            _comparison("memory_mrr_at_5", MetricDirection.HIGHER_IS_BETTER, baseline_mrr, current_mrr, 73),
            _comparison("expired_or_superseded_recall_rate", MetricDirection.LOWER_IS_BETTER, baseline_invalid, current_invalid, 74),
        ),
        details={
            "cases": len(queries),
            "memory_records": len(memories),
            "families": list(_FAMILIES),
            "case_results": case_rows,
            "production_components": ["IncidentMemoryIndex"],
        },
    )


def _memories(count: int) -> list[IncidentMemory]:
    rows: list[IncidentMemory] = []
    for index in range(count):
        family = _FAMILIES[index % len(_FAMILIES)]
        lifecycle = index % 6
        verification = "verified" if lifecycle < 3 else "provisional" if lifecycle < 5 else "superseded"
        expires_at = NOW - timedelta(hours=1) if verification == "provisional" else None
        description = {
            "telemetry": "Payment telemetry tracking events were missing.",
            "inventory": "Promotion inventory stock was depleted.",
            "allocation": "Experiment allocation had a sample ratio mismatch.",
            "android": "Android payment checkout regressed after a release.",
            "channel": "Acquisition channel mix shifted toward low conversion traffic.",
        }[family]
        rows.append(
            IncidentMemory(
                id=f"mem-{index:04d}",
                text=f"{description} Case {index}.",
                memory_type="episodic_incident",
                verification=verification,
                confidence=0.9,
                provenance_ids=(f"inv-{index}",),
                tags={"product": "forensics", "family": family},
                created_at=NOW - timedelta(hours=index),
                expires_at=expires_at,
            )
        )
    return rows


def _dense(text: str) -> list[float]:
    lowered = text.lower()
    groups = (
        ("telemetry", "tracking"),
        ("inventory", "stock"),
        ("allocation", "ratio"),
        ("android", "checkout"),
        ("channel", "acquisition"),
    )
    return [*[float(any(token in lowered for token in group)) for group in groups], 1.0]


def _precision(ranking: list[str], relevant: set[str], k: int) -> float:
    return len(set(ranking[:k]).intersection(relevant)) / k


def _recall(ranking: list[str], relevant: set[str], k: int) -> float:
    return len(set(ranking[:k]).intersection(relevant)) / len(relevant) if relevant else 1.0


def _mrr(ranking: list[str], relevant: set[str]) -> float:
    rank = next((index for index, item in enumerate(ranking, start=1) if item in relevant), None)
    return 0.0 if rank is None else 1.0 / rank


def _comparison(
    metric: str,
    direction: MetricDirection,
    baseline: list[float],
    current: list[float],
    seed: int,
) -> MetricComparison:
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
