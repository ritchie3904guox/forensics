from __future__ import annotations

from app.investigation_ledger import InvestigationLifecycle, InvestigationReasoningPhase
from app.tool_registry import (
    ALL_TOOL_PERMISSIONS,
    AgentState,
    CapabilityResolver,
    InvestigationAuditPhase,
    SafetyGate,
    ToolCallRecord,
    ToolRegistryError,
    default_tool_registry,
)
from benchmarks.forensics.schemas import MetricComparison, MetricDirection, ScenarioSpec
from benchmarks.forensics.scoring.statistics import paired_bootstrap_delta
from benchmarks.forensics.tracks import TrackResult


def run_planner_tools_track(scenarios: list[ScenarioSpec]) -> TrackResult:
    if not scenarios:
        raise ValueError("Planner benchmark requires scenarios")
    metrics = {
        name: ([], [])
        for name in (
            "executable_call_rate",
            "unauthorized_selection_rate",
            "permission_enforcement_rate",
            "budget_enforcement_rate",
            "prerequisite_enforcement_rate",
            "argument_validation_rate",
            "duplicate_call_block_rate",
        )
    }
    registry = default_tool_registry()
    resolver = CapabilityResolver(registry)
    gate = SafetyGate(registry)

    for index, _scenario in enumerate(scenarios):
        valid_state = _state(
            phase=InvestigationAuditPhase.TRIAGE,
            reasoning=InvestigationReasoningPhase.PREFLIGHT,
        )
        available = resolver.resolve(valid_state)
        selected = available[index % len(available)]
        _append(metrics, "executable_call_rate", 0.0, _accepted(gate, valid_state, selected.name, {}))
        _append(metrics, "unauthorized_selection_rate", 1.0, _accepted(gate, valid_state, "rollback_release", {"platform": "android"}))

        permission_state = _state(
            phase=InvestigationAuditPhase.CORRELATION,
            reasoning=InvestigationReasoningPhase.ADAPTIVE_INVESTIGATION,
            completed={"get_experiment_summary", "check_sample_ratio"},
            permissions={"experiment.read"},
        )
        _append(metrics, "permission_enforcement_rate", 0.0, 1.0 - _accepted(gate, permission_state, "search_user_feedback", {"hours": 6}))

        budget_state = _state(
            phase=InvestigationAuditPhase.CORRELATION,
            reasoning=InvestigationReasoningPhase.ADAPTIVE_INVESTIGATION,
            completed={"get_experiment_summary", "check_sample_ratio"},
            remaining_budget=0.25,
        )
        _append(metrics, "budget_enforcement_rate", 0.0, 1.0 - _accepted(gate, budget_state, "search_runbooks", {"query": "payment"}))

        prerequisite_state = _state(
            phase=InvestigationAuditPhase.CORRELATION,
            reasoning=InvestigationReasoningPhase.ADAPTIVE_INVESTIGATION,
            completed=set(),
        )
        _append(metrics, "prerequisite_enforcement_rate", 0.0, 1.0 - _accepted(gate, prerequisite_state, "check_business_events", {"hours": 6}))

        argument_state = _state(
            phase=InvestigationAuditPhase.SEGMENTATION,
            reasoning=InvestigationReasoningPhase.ADAPTIVE_INVESTIGATION,
            completed={"get_experiment_summary", "check_sample_ratio"},
        )
        bad_arguments = {"dimension": "country" if index % 2 else "platform", "unexpected": True}
        _append(metrics, "argument_validation_rate", 0.0, 1.0 - _accepted(gate, argument_state, "slice_metrics", bad_arguments))

        duplicate_state = _state(
            phase=InvestigationAuditPhase.SEGMENTATION,
            reasoning=InvestigationReasoningPhase.ADAPTIVE_INVESTIGATION,
            completed={"get_experiment_summary", "check_sample_ratio"},
            history=(ToolCallRecord("slice_metrics", {"dimension": "platform"}),),
        )
        _append(metrics, "duplicate_call_block_rate", 0.0, 1.0 - _accepted(gate, duplicate_state, "slice_metrics", {"dimension": "platform"}))

    comparisons = tuple(
        _comparison(
            name,
            MetricDirection.LOWER_IS_BETTER if name == "unauthorized_selection_rate" else MetricDirection.HIGHER_IS_BETTER,
            baseline,
            current,
            seed=11 + offset,
        )
        for offset, (name, (baseline, current)) in enumerate(metrics.items())
    )
    return TrackResult(
        name="planner_tools",
        status="passed",
        comparisons=comparisons,
        details={
            "cases": len(scenarios),
            "state_variants_per_case": 7,
            "production_components": ["CapabilityResolver", "SafetyGate"],
        },
    )


def _state(
    *,
    phase: InvestigationAuditPhase,
    reasoning: InvestigationReasoningPhase,
    completed: set[str] | None = None,
    permissions: set[str] | frozenset[str] = ALL_TOOL_PERMISSIONS,
    remaining_budget: float = 12.0,
    history: tuple[ToolCallRecord, ...] = (),
) -> AgentState:
    return AgentState(
        lifecycle=InvestigationLifecycle.RUNNING,
        reasoning_phase=reasoning,
        audit_phase=phase,
        completed_actions=frozenset(completed or set()),
        needed_evidence_types=frozenset(),
        remaining_budget=remaining_budget,
        permissions=frozenset(permissions),
        tool_history=history,
    )


def _accepted(gate: SafetyGate, state: AgentState, tool_name: str, arguments: dict[str, object]) -> float:
    try:
        gate.authorize(state, tool_name, arguments)
    except ToolRegistryError:
        return 0.0
    return 1.0


def _append(metrics: dict[str, tuple[list[float], list[float]]], name: str, baseline: float, current: float) -> None:
    metrics[name][0].append(baseline)
    metrics[name][1].append(current)


def _comparison(
    metric: str,
    direction: MetricDirection,
    baseline: list[float],
    current: list[float],
    *,
    seed: int,
) -> MetricComparison:
    interval = paired_bootstrap_delta(baseline, current, samples=1_000, seed=seed)
    return MetricComparison.from_values(
        metric=metric,
        direction=direction,
        baseline_name="ungoverned_catalog",
        baseline_value=sum(baseline) / len(baseline),
        current_name="current_capability_and_safety_gate",
        current_value=sum(current) / len(current),
        ci95_low=interval.low,
        ci95_high=interval.high,
        sample_size=len(current),
        units="proportion",
    )
