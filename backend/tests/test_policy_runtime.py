from __future__ import annotations

from pathlib import Path

from app.agentic_rl import DiagnosticAction
from app.experiment_domain import ScenarioType
from app.policy_runtime import InvestigationPolicyRouter
from app.simulator import generate_scenario


class ScriptedPolicy:
    def __init__(self, actions: list[DiagnosticAction]):
        self.actions = iter(actions)

    def select_action(self, state):
        return next(self.actions)


def test_missing_iql_checkpoint_falls_back_with_auditable_metadata(tmp_path: Path) -> None:
    scenario = generate_scenario(ScenarioType.TELEMETRY_LOSS, seed=3600, split="test")
    router = InvestigationPolicyRouter(iql_checkpoint=tmp_path / "missing.pt")

    result = router.run("iql", scenario)

    assert result.root_cause == "telemetry_loss"
    assert result.policy_requested == "iql"
    assert result.policy_used == "heuristic"
    assert result.degraded is True
    assert "checkpoint" in result.degradation_reason.lower()


def test_iql_policy_drives_real_tool_trace_but_cannot_execute_guarded_action() -> None:
    scenario = generate_scenario(ScenarioType.ANDROID_PAYMENT_REGRESSION, seed=3601, split="test")
    policy = ScriptedPolicy(
        [
            DiagnosticAction.GET_SUMMARY,
            DiagnosticAction.CHECK_SAMPLE_RATIO,
            DiagnosticAction.SLICE_METRICS,
            DiagnosticAction.LIST_RELEASES,
            DiagnosticAction.FINALIZE,
        ]
    )
    router = InvestigationPolicyRouter(iql_policy=policy)

    result = router.run("iql", scenario)

    assert result.policy_used == "iql"
    assert result.degraded is False
    assert result.root_cause == "android_payment_regression"
    assert result.status == "awaiting_approval"
    assert result.action_executed is False
    assert [step.action for step in result.steps] == [
        "get_experiment_summary",
        "check_sample_ratio",
        "slice_metrics",
        "list_recent_releases",
    ]


def test_invalid_llm_decision_falls_back_to_heuristic() -> None:
    scenario = generate_scenario(ScenarioType.INVENTORY_DEPLETION, seed=3602, split="test")

    class InvalidLLMPolicy:
        def select_action(self, state):
            raise ValueError("Invalid structured decision")

    router = InvestigationPolicyRouter(llm_policy=InvalidLLMPolicy())
    result = router.run("llm", scenario)

    assert result.root_cause == "inventory_depletion"
    assert result.policy_requested == "llm"
    assert result.policy_used == "heuristic"
    assert result.degraded is True
    assert "invalid structured decision" in result.degradation_reason.lower()
