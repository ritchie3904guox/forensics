from __future__ import annotations

from app.investigation_ledger import InvestigationLifecycle, InvestigationReasoningPhase
from app.tool_registry import (
    ALL_TOOL_PERMISSIONS,
    AgentState,
    CapabilityResolver,
    InvestigationAuditPhase,
    default_tool_registry,
)
from benchmarks.experimentops.baselines.checklist_policy import ChecklistPolicy
from benchmarks.experimentops.baselines.heuristic_policy import HeuristicPolicy
from benchmarks.experimentops.baselines.random_policy import RandomValidPolicy


def _state() -> AgentState:
    return AgentState(
        lifecycle=InvestigationLifecycle.RUNNING,
        reasoning_phase=InvestigationReasoningPhase.PREFLIGHT,
        audit_phase=InvestigationAuditPhase.TRIAGE,
        completed_actions=frozenset(),
        needed_evidence_types=frozenset({"metric"}),
        remaining_budget=12.0,
        permissions=ALL_TOOL_PERMISSIONS,
    )


def test_random_policy_is_seeded_and_only_selects_current_capabilities() -> None:
    state = _state()
    policy = RandomValidPolicy(seed=42)
    selected = policy.select(state)
    available = {item.name for item in CapabilityResolver(default_tool_registry()).resolve(state)}

    assert selected.tool_name in available
    assert RandomValidPolicy(seed=42).select(state) == selected


def test_checklist_starts_with_mandatory_summary() -> None:
    selected = ChecklistPolicy().select(_state())

    assert selected.tool_name == "get_experiment_summary"
    assert selected.arguments == {}


def test_heuristic_does_not_read_oracle_and_uses_public_events() -> None:
    state = _state()
    public_records = {
        "metrics": {"control_sample_size": 10_000, "treatment_sample_size": 10_000},
        "events": [{"kind": "release", "platform": "android"}],
    }

    decision = HeuristicPolicy().select(state, public_records=public_records)

    assert decision.tool_name == "get_experiment_summary"
    assert "oracle" not in repr(decision).lower()
