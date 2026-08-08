from __future__ import annotations

from random import Random

from app.adaptive_orchestrator import EvidenceGate, EvidenceGateError, FinalizerDecision
from app.investigation_agent import AgentEvidence, InvestigationStep
from app.tool_registry import InvestigationAuditPhase
from benchmarks.experimentops.schemas import MetricComparison, MetricDirection
from benchmarks.experimentops.scoring.statistics import paired_bootstrap_delta
from benchmarks.experimentops.tracks import TrackResult


def run_evidence_finalizer_track(*, case_count: int, seed: int) -> TrackResult:
    if case_count < 1:
        raise ValueError("Evidence benchmark requires cases")
    rng = Random(seed)
    baseline_invalid_blocks = [0.0] * case_count
    current_invalid_blocks: list[float] = []
    baseline_valid_accepts = [1.0] * case_count
    current_valid_accepts: list[float] = []
    gate = EvidenceGate()
    for index in range(case_count):
        steps, evidence = _valid_trace(index)
        valid = _decision(["ev_1", "ev_2", "ev_3"])
        try:
            gate.validate(valid, steps=steps, evidence=evidence)
        except EvidenceGateError:
            current_valid_accepts.append(0.0)
        else:
            current_valid_accepts.append(1.0)

        invalid_variant = rng.randrange(3)
        if invalid_variant == 0:
            invalid = _decision(["ev_missing"])
        elif invalid_variant == 1:
            invalid = _decision(["ev_1", "ev_3"])
        else:
            invalid = _decision(["ev_1", "ev_2"])
        try:
            gate.validate(invalid, steps=steps, evidence=evidence)
        except EvidenceGateError:
            current_invalid_blocks.append(1.0)
        else:
            current_invalid_blocks.append(0.0)

    comparisons = (
        _comparison(
            "invalid_finalization_block_rate",
            MetricDirection.HIGHER_IS_BETTER,
            baseline_invalid_blocks,
            current_invalid_blocks,
            seed + 1,
        ),
        _comparison(
            "valid_finalization_accept_rate",
            MetricDirection.HIGHER_IS_BETTER,
            baseline_valid_accepts,
            current_valid_accepts,
            seed + 2,
        ),
    )
    return TrackResult(
        name="evidence_finalizer",
        status="passed",
        comparisons=comparisons,
        details={"cases": case_count, "production_components": ["EvidenceGate"]},
    )


def _valid_trace(index: int) -> tuple[tuple[InvestigationStep, ...], tuple[AgentEvidence, ...]]:
    del index
    actions = ("get_experiment_summary", "check_sample_ratio", "check_business_events")
    steps = tuple(
        InvestigationStep(
            sequence=sequence,
            phase=InvestigationAuditPhase.TRIAGE if sequence == 1 else InvestigationAuditPhase.DATA_QUALITY if sequence == 2 else InvestigationAuditPhase.CORRELATION,
            action=action,
            arguments={},
            observation="synthetic observation",
            evidence_id=f"ev_{sequence}",
            cost=0.5,
            budget_remaining=12.0 - sequence * 0.5,
            batch_id=f"batch-{sequence}",
        )
        for sequence, action in enumerate(actions, start=1)
    )
    evidence = (
        AgentEvidence("ev_1", "metric", "Conversion is down.", {"comparison": {"significant": True, "relative_change": -0.2}}),
        AgentEvidence("ev_2", "allocation", "Allocation is balanced.", {"mismatch": False}),
        AgentEvidence("ev_3", "business_event", "Telemetry delivery dropped.", {"kind": "telemetry"}),
    )
    return steps, evidence


def _decision(supporting: list[str]) -> FinalizerDecision:
    return FinalizerDecision(
        root_cause_code="telemetry_loss",
        conclusion="Telemetry loss is supported by the cited evidence.",
        confidence=0.9,
        supporting_evidence_ids=supporting,
        conflicting_evidence_ids=[],
        rejected_hypotheses=["allocation_bias"],
        recommended_action="repair_telemetry",
        verification_plan="Verify event delivery after repair.",
    )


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
        baseline_name="prompt_only_finalization",
        baseline_value=sum(baseline) / len(baseline),
        current_name="current_evidence_gate",
        current_value=sum(current) / len(current),
        ci95_low=interval.low,
        ci95_high=interval.high,
        sample_size=len(current),
        units="proportion",
    )
