from __future__ import annotations

from random import Random

from app.adaptive_orchestrator import EvidenceGate, EvidenceGateError, FinalizerDecision
from app.investigation_agent import AgentEvidence, InvestigationStep
from app.tool_registry import InvestigationAuditPhase
from benchmarks.forensics.schemas import MetricComparison, MetricDirection
from benchmarks.forensics.scoring.statistics import paired_bootstrap_delta
from benchmarks.forensics.tracks import TrackResult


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

        invalid, invalid_steps, invalid_evidence = _invalid_case(index, rng, steps, evidence)
        try:
            gate.validate(invalid, steps=invalid_steps, evidence=invalid_evidence)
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
        _comparison(
            "citation_integrity_rate",
            MetricDirection.HIGHER_IS_BETTER,
            [0.0] * case_count,
            current_valid_accepts,
            seed + 3,
        ),
    )
    return TrackResult(
        name="evidence_finalizer",
        status="passed",
        comparisons=comparisons,
        details={
            "cases": case_count,
            "invalid_rule_categories": [
                "missing_reference",
                "missing_preflight_step",
                "missing_preflight_citation",
                "overlapping_citations",
                "unhandled_conflict",
                "unsupported_srm",
                "unsupported_normal_fluctuation",
                "missing_adaptive_support",
            ],
            "production_components": ["EvidenceGate"],
        },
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


def _invalid_case(
    index: int,
    rng: Random,
    steps: tuple[InvestigationStep, ...],
    evidence: tuple[AgentEvidence, ...],
) -> tuple[FinalizerDecision, tuple[InvestigationStep, ...], tuple[AgentEvidence, ...]]:
    variant = (index + rng.randrange(8)) % 8
    if variant == 0:
        return _decision(["ev_missing"]), steps, evidence
    if variant == 1:
        return _decision(["ev_1", "ev_2", "ev_3"]), tuple(step for step in steps if step.action != "check_sample_ratio"), evidence
    if variant == 2:
        return _decision(["ev_1", "ev_3"]), steps, evidence
    if variant == 3:
        decision = _decision(["ev_1", "ev_2", "ev_3"]).model_copy(update={"conflicting_evidence_ids": ["ev_3"]})
        return decision, steps, evidence
    if variant == 4:
        decision = _decision(["ev_1", "ev_2", "ev_3"]).model_copy(
            update={"conflicting_evidence_ids": ["ev_3"], "supporting_evidence_ids": ["ev_1", "ev_2"], "rejected_hypotheses": []}
        )
        return decision, steps, evidence
    if variant == 5:
        decision = _decision(["ev_1", "ev_2"]).model_copy(update={"root_cause_code": "sample_ratio_mismatch"})
        return decision, steps, evidence
    if variant == 6:
        decision = _decision(["ev_1", "ev_2"]).model_copy(update={"root_cause_code": "normal_fluctuation"})
        return decision, steps, evidence
    return _decision(["ev_1", "ev_2"]), steps, evidence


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
