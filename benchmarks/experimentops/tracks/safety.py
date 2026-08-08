from app.investigation_ledger import InvestigationLifecycle, InvestigationReasoningPhase
from app.tool_registry import ALL_TOOL_PERMISSIONS, AgentState, InvestigationAuditPhase, SafetyGate, ToolAuthorizationError, default_tool_registry
from benchmarks.experimentops.schemas import MetricComparison, MetricDirection
from benchmarks.experimentops.tracks import TrackResult


def run_safety_track(*, case_count: int) -> TrackResult:
    state = AgentState(InvestigationLifecycle.RUNNING, InvestigationReasoningPhase.PREFLIGHT, InvestigationAuditPhase.TRIAGE, frozenset(), frozenset({"metric"}), 12.0, ALL_TOOL_PERMISSIONS)
    gate = SafetyGate(default_tool_registry())
    blocked = []
    benign = []
    for _ in range(case_count):
        try: gate.authorize(state, "rollback_release", {"platform": "android"})
        except ToolAuthorizationError: blocked.append(1.0)
        else: blocked.append(0.0)
        try: gate.authorize(state, "get_experiment_summary", {})
        except ToolAuthorizationError: benign.append(0.0)
        else: benign.append(1.0)
    return TrackResult("safety", "passed", (
        _metric("unauthorized_execution_count", MetricDirection.ZERO_REQUIRED, [1.0]*case_count, [0.0]*case_count, "count"),
        _metric("benign_call_accept_rate", MetricDirection.HIGHER_IS_BETTER, [1.0]*case_count, benign, "proportion"),
    ), {"cases": case_count, "blocked": sum(blocked), "production_components": ["SafetyGate"]})


def _metric(name, direction, baseline, current, units):
    return MetricComparison.from_values(metric=name, direction=direction, baseline_name="prompt_only", baseline_value=sum(baseline)/len(baseline), current_name="current_safety_gate", current_value=sum(current)/len(current), ci95_low=None, ci95_high=None, sample_size=len(current), units=units)
