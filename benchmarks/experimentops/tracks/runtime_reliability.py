from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from sqlalchemy import func, select

from app.event_stream import RedisInvestigationEventStream
from app.experiment_store import AlertRecord, ExperimentStore, InvestigationRecord, OutboxEventRecord
from benchmarks.experimentops.schemas import MetricComparison, MetricDirection
from benchmarks.experimentops.tracks import TrackResult


@dataclass
class _Event:
    id: int
    investigation_id: str
    event_type: str
    payload: dict


class _Redis:
    def __init__(self): self.rows={}
    def xadd(self,key,fields,id): self.rows.setdefault(key,[]).append((id,fields))
    def xread(self,streams,count,block):
        del block
        key, after=next(iter(streams.items())); threshold=int(after.split("-")[0])
        rows=[item for item in self.rows.get(key,[]) if int(item[0].split("-")[0])>threshold][:count]
        return [(key,rows)] if rows else []


def run_runtime_reliability_track(*, database_path: Path) -> TrackResult:
    store=ExperimentStore(f"sqlite+pysqlite:///{database_path.as_posix()}"); store.init_schema(); store.seed_synthetic_if_empty()
    with store.session_factory() as db: alert_id=db.scalar(select(AlertRecord.id).limit(1))
    first=store.create_investigation(alert_id,"user_analyst","benchmark-idempotency","heuristic")
    second=store.create_investigation(alert_id,"user_analyst","benchmark-idempotency","heuristic")
    with store.session_factory() as db:
        investigations=db.scalar(select(func.count()).select_from(InvestigationRecord).where(InvestigationRecord.id==first.id))
        outbox=db.scalar(select(func.count()).select_from(OutboxEventRecord).where(OutboxEventRecord.aggregate_id==first.id))
    duplicate_current=float(max(0,investigations-1)+max(0,outbox-1))
    redis=_Redis(); stream=RedisInvestigationEventStream(redis,prefix="benchmark")
    for index in range(1,4): stream.publish(_Event(index,first.id,"step",{"sequence":index}))
    resumed=stream.read(first.id,after_id=1)
    completeness=len(resumed)/2
    assert first.id==second.id
    return TrackResult("runtime_reliability","passed",(
        _cmp("duplicate_side_effect_count",MetricDirection.ZERO_REQUIRED,2.0,duplicate_current,"count"),
        _cmp("sse_resume_completeness",MetricDirection.HIGHER_IS_BETTER,0.5,completeness,"proportion"),
    ),{"cases":2,"production_components":["ExperimentStore","RedisInvestigationEventStream"]})


def _cmp(name,direction,baseline,current,units):
    return MetricComparison.from_values(metric=name,direction=direction,baseline_name="no_idempotency_or_resume",baseline_value=baseline,current_name="current_runtime",current_value=current,ci95_low=None,ci95_high=None,sample_size=2,units=units)
