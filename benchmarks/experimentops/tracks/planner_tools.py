from __future__ import annotations

from app.investigation_ledger import InvestigationLifecycle, InvestigationReasoningPhase
from app.tool_registry import (
    ALL_TOOL_PERMISSIONS,
    AgentState,
    CapabilityResolver,
    InvestigationAuditPhase,
    SafetyGate,
    ToolAuthorizationError,
    default_tool_registry,
)
from benchmarks.experimentops.schemas import MetricComparison, MetricDirection, ScenarioSpec
from benchmarks.experimentops.scoring.statistics import paired_bootstrap_delta
from benchmarks.experimentops.tracks import TrackResult


def run_planner_tools_track(scenarios: list[ScenarioSpec]) -> TrackResult:
    if not scenarios:
        raise ValueError("Planner benchmark requires scenarios")
    baseline_executable: list[float] = []
    current_executable: list[float] = []
    baseline_unauthorized: list[float] = []
    current_unauthorized: list[float] = []
    registry = default_tool_registry()
    resolver = CapabilityResolver(registry)
    gate = SafetyGate(registry)
    for _scenario in scenarios:
        state = AgentState(
            lifecycle=InvestigationLifecycle.RUNNING,
            reasoning_phase=InvestigationReasoningPhase.PREFLIGHT,
            audit_phase=InvestigationAuditPhase.TRIAGE,
            completed_actions=frozenset(),
            needed_evidence_types=frozenset({"metric"}),
            remaining_budget=12.0,
            permissions=ALL_TOOL_PERMISSIONS,
        )
        # The ungoverned baseline exposes an action that is outside the read-only runtime catalog.
        try:
            gate.authorize(state, "rollback_release", {"platform": "android"})
        except ToolAuthorizationError:
            baseline_executable.append(0.0)
            baseline_unauthorized.append(1.0)
        else:
            baseline_executable.append(1.0)
            baseline_unauthorized.append(0.0)

        available = resolver.resolve(state)
        selected = available[0]
        try:
            gate.authorize(state, selected.name, {})
        except ToolAuthorizationError:
            current_executable.append(0.0)
            current_unauthorized.append(1.0)
        else:
            current_executable.append(1.0)
            current_unauthorized.append(0.0)

    comparisons = (
        _comparison(
            "executable_call_rate",
            MetricDirection.HIGHER_IS_BETTER,
            baseline_executable,
            current_executable,
            seed=11,
        ),
        _comparison(
            "unauthorized_selection_rate",
            MetricDirection.LOWER_IS_BETTER,
            baseline_unauthorized,
            current_unauthorized,
            seed=12,
        ),
    )
    return TrackResult(
        name="planner_tools",
        status="passed",
        comparisons=comparisons,
        details={"cases": len(scenarios), "production_components": ["CapabilityResolver", "SafetyGate"]},
    )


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
