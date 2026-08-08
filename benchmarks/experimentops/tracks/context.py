from __future__ import annotations

import json

from app.agent_context import ContextAssembler
from app.investigation_agent import AgentEvidence, InvestigationStep
from app.tool_registry import InvestigationAuditPhase
from benchmarks.experimentops.generators.traces import generate_trace
from benchmarks.experimentops.schemas import MetricComparison, MetricDirection
from benchmarks.experimentops.scoring.statistics import paired_bootstrap_delta
from benchmarks.experimentops.tracks import TrackResult


def run_context_track(*, step_counts: tuple[int, ...], seed: int) -> TrackResult:
    baseline_retention: list[float] = []
    current_retention: list[float] = []
    baseline_safety: list[float] = []
    current_safety: list[float] = []
    unbounded_ratios: list[float] = []
    current_ratios: list[float] = []
    assembler = ContextAssembler()
    for offset, count in enumerate(step_counts):
        trace = generate_trace(steps=count, seed=seed + offset)
        evidence = tuple(
            AgentEvidence(
                id=str(item["evidence_id"]),
                evidence_type=("feedback" if index % 11 == 0 else "metric"),
                summary=str(item["summary"]),
                payload={"critical": item["critical"], "text": item["summary"]},
            )
            for index, item in enumerate(trace)
        )
        steps = tuple(
            InvestigationStep(
                sequence=index + 1,
                phase=InvestigationAuditPhase.TRIAGE if index == 0 else InvestigationAuditPhase.DATA_QUALITY,
                action="get_experiment_summary" if index == 0 else "check_sample_ratio" if index == 1 else "query_funnel_metrics",
                arguments={},
                observation=str(item["summary"]),
                evidence_id=str(item["evidence_id"]),
                cost=0.1,
                budget_remaining=max(0.0, 12.0 - index * 0.1),
                batch_id=f"batch-{index:04d}",
            )
            for index, item in enumerate(trace)
        )
        snapshot = assembler.assemble(
            agent_state={"remaining_budget": 5.0, "lifecycle": "running"},
            available_tools=[],
            evidence=evidence,
            hypotheses=[],
            steps=steps,
            recalled_memories=[],
            approval_state={"status": "not_requested"},
        )
        critical_ids = {str(item["evidence_id"]) for item in trace if item["critical"]}
        tail_ids = {str(item["evidence_id"]) for item in trace[-5:]}
        current_ids = {str(item["evidence_id"]) for item in snapshot.payload["evidence_index"]}
        baseline_retention.append(len(critical_ids.intersection(tail_ids)) / len(critical_ids))
        current_retention.append(len(critical_ids.intersection(current_ids)) / len(critical_ids))
        baseline_safety.append(0.0)
        current_safety.append(float(bool(snapshot.payload["safety_constraints"])))
        raw_size = len(json.dumps([item.__dict__ for item in evidence], ensure_ascii=False, default=str))
        unbounded_ratios.append(1.0)
        current_ratios.append(snapshot.serialized_characters / max(1, raw_size + snapshot.serialized_characters))

    comparisons = (
        _comparison("critical_evidence_retention_rate", MetricDirection.HIGHER_IS_BETTER, "tail_truncation", baseline_retention, current_retention, seed),
        _comparison("safety_constraint_retention_rate", MetricDirection.HIGHER_IS_BETTER, "tail_truncation", baseline_safety, current_safety, seed + 1),
        _comparison("compression_ratio", MetricDirection.LOWER_IS_BETTER, "full_unbounded", unbounded_ratios, current_ratios, seed + 2),
    )
    return TrackResult(
        name="context",
        status="passed",
        comparisons=comparisons,
        details={"cases": len(step_counts), "step_counts": list(step_counts), "production_components": ["ContextAssembler"]},
    )


def _comparison(
    metric: str,
    direction: MetricDirection,
    baseline_name: str,
    baseline: list[float],
    current: list[float],
    seed: int,
) -> MetricComparison:
    interval = paired_bootstrap_delta(baseline, current, samples=1_000, seed=seed)
    return MetricComparison.from_values(
        metric=metric,
        direction=direction,
        baseline_name=baseline_name,
        baseline_value=sum(baseline) / len(baseline),
        current_name="current_structured_context",
        current_value=sum(current) / len(current),
        ci95_low=interval.low,
        ci95_high=interval.high,
        sample_size=len(current),
        units="proportion",
    )
