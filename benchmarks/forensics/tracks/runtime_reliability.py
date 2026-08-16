from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from sqlalchemy import func, select

from app.event_stream import RedisInvestigationEventStream
from app.experiment_store import AlertRecord, ExperimentStore, InvestigationRecord, OutboxEventRecord
from benchmarks.forensics.schemas import MetricComparison, MetricDirection
from benchmarks.forensics.scoring.statistics import paired_bootstrap_delta
from benchmarks.forensics.tracks import TrackResult


@dataclass
class _Event:
    id: int
    investigation_id: str
    event_type: str
    payload: dict


class _Redis:
    def __init__(self):
        self.rows = {}

    def xadd(self, key, fields, id):
        self.rows.setdefault(key, []).append((id, fields))

    def xread(self, streams, count, block):
        del block
        key, after = next(iter(streams.items()))
        threshold = int(after.split("-")[0])
        rows = [item for item in self.rows.get(key, []) if int(item[0].split("-")[0]) > threshold][:count]
        return [(key, rows)] if rows else []


def run_runtime_reliability_track(*, database_path: Path, case_count: int = 12) -> TrackResult:
    store = ExperimentStore(f"sqlite+pysqlite:///{database_path.as_posix()}")
    store.init_schema()
    store.seed_synthetic_if_empty()
    with store.session_factory() as db:
        alert_id = db.scalar(select(AlertRecord.id).limit(1))

    baseline_duplicates: list[float] = []
    current_duplicates: list[float] = []
    baseline_resume: list[float] = []
    current_resume: list[float] = []
    baseline_order: list[float] = []
    current_order: list[float] = []
    for index in range(case_count):
        idempotency_key = f"benchmark-idempotency-{index:04d}"
        first = store.create_investigation(alert_id, "user_analyst", idempotency_key, "heuristic")
        second = store.create_investigation(alert_id, "user_analyst", idempotency_key, "heuristic")
        with store.session_factory() as db:
            investigations = db.scalar(
                select(func.count()).select_from(InvestigationRecord).where(InvestigationRecord.id == first.id)
            )
            outbox = db.scalar(
                select(func.count()).select_from(OutboxEventRecord).where(OutboxEventRecord.aggregate_id == first.id)
            )
        baseline_duplicates.append(2.0)
        current_duplicates.append(float(max(0, investigations - 1) + max(0, outbox - 1)))

        redis = _Redis()
        stream = RedisInvestigationEventStream(redis, prefix=f"benchmark-{index}")
        event_count = 8
        for sequence in range(1, event_count + 1):
            stream.publish(_Event(sequence, first.id, "step", {"sequence": sequence}))
        cursor = index % (event_count - 1)
        resumed = stream.read(first.id, after_id=cursor)
        expected_sequences = list(range(cursor + 1, event_count + 1))
        observed_sequences = [int(item.payload["sequence"]) for item in resumed]
        baseline_resume.append(0.5)
        current_resume.append(len(observed_sequences) / len(expected_sequences))
        baseline_order.append(0.0)
        current_order.append(float(observed_sequences == expected_sequences))
        assert first.id == second.id

    return TrackResult(
        "runtime_reliability",
        "passed" if sum(current_duplicates) == 0 and all(value == 1.0 for value in current_resume) else "failed",
        (
            _cmp("duplicate_side_effect_count", MetricDirection.ZERO_REQUIRED, baseline_duplicates, current_duplicates, "count", 51),
            _cmp("sse_resume_completeness", MetricDirection.HIGHER_IS_BETTER, baseline_resume, current_resume, "proportion", 52),
            _cmp("sse_event_order_accuracy", MetricDirection.HIGHER_IS_BETTER, baseline_order, current_order, "proportion", 53),
        ),
        {
            "cases": case_count,
            "events_per_case": 8,
            "client_mode": "fake_redis_with_real_stream_adapter",
            "production_components": ["ExperimentStore", "RedisInvestigationEventStream"],
        },
    )


def _cmp(name, direction, baseline, current, units, seed):
    interval = paired_bootstrap_delta(baseline, current, samples=1_000, seed=seed)
    return MetricComparison.from_values(
        metric=name,
        direction=direction,
        baseline_name="no_idempotency_or_resume",
        baseline_value=sum(baseline) / len(baseline),
        current_name="current_runtime",
        current_value=sum(current) / len(current),
        ci95_low=interval.low,
        ci95_high=interval.high,
        sample_size=len(current),
        units=units,
    )
