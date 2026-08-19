from __future__ import annotations

from collections import deque
from dataclasses import dataclass
import inspect

import pytest

from app.adaptive_orchestrator import (
    AdaptiveInvestigationOrchestrator,
    FinalizerDecision,
    HypothesisUpdate,
    PlannerDecision,
    PlannerToolCall,
)
from app.experiment_domain import ScenarioType
from app.simulator import generate_scenario


def call(tool_name: str, arguments: dict, reason: str = "Collect discriminating evidence.") -> PlannerDecision:
    return PlannerDecision(
        decision_type="call_tool",
        current_focus=reason,
        hypothesis_updates=[],
        tool_call=PlannerToolCall(
            name=tool_name,
            arguments=arguments,
            expected_signal="A factual signal that separates the active hypotheses.",
        ),
        reason_summary=reason,
    )


def finish(reason: str = "The cited evidence is sufficient for synthesis.") -> PlannerDecision:
    return PlannerDecision(
        decision_type="finalize",
        current_focus="Synthesize the current evidence ledger.",
        hypothesis_updates=[],
        reason_summary=reason,
    )


@dataclass(frozen=True)
class ScenarioScript:
    plans: tuple[PlannerDecision, ...]
    finalizer: FinalizerDecision
    expected_actions: tuple[str, ...]
    expected_status: str


class ScriptedPlannerFinalizer:
    def __init__(self, script: ScenarioScript):
        self.plans = deque(script.plans)
        self.finalizer_decision = script.finalizer
        self.plan_calls: list[dict] = []
        self.finalize_calls: list[dict] = []

    def plan(self, **kwargs) -> PlannerDecision:
        self.plan_calls.append(kwargs)
        return self.plans.popleft()

    def finalize(self, **kwargs) -> FinalizerDecision:
        self.finalize_calls.append(kwargs)
        return self.finalizer_decision


SCENARIOS = {
    ScenarioType.NORMAL_FLUCTUATION: ScenarioScript(
        plans=(finish(),),
        finalizer=FinalizerDecision(
            root_cause_code="normal_fluctuation",
            conclusion="The change is not statistically material after allocation quality passed.",
            confidence=0.9,
            supporting_evidence_ids=["ev_1", "ev_2"],
            conflicting_evidence_ids=[],
            rejected_hypotheses=["allocation_bias"],
            recommended_action="continue_observation",
            verification_plan="Continue monitoring the primary metric.",
        ),
        expected_actions=("get_experiment_summary", "check_sample_ratio"),
        expected_status="completed",
    ),
    ScenarioType.SAMPLE_RATIO_MISMATCH: ScenarioScript(
        plans=(finish(),),
        finalizer=FinalizerDecision(
            root_cause_code="sample_ratio_mismatch",
            conclusion="Observed allocation differs materially from the expected split.",
            confidence=0.98,
            supporting_evidence_ids=["ev_1", "ev_2"],
            conflicting_evidence_ids=[],
            rejected_hypotheses=[],
            recommended_action="repair_allocation",
            verification_plan="Re-run the sample-ratio check after allocation repair.",
        ),
        expected_actions=("get_experiment_summary", "check_sample_ratio"),
        expected_status="completed",
    ),
    ScenarioType.ANDROID_PAYMENT_REGRESSION: ScenarioScript(
        plans=(
            call("slice_metrics", {"dimension": "platform"}),
            call("list_recent_releases", {"platform": "android", "hours": 12}),
            finish(),
        ),
        finalizer=FinalizerDecision(
            root_cause_code="android_payment_regression",
            conclusion="The Android-only loss aligns with a recent checkout release.",
            confidence=0.94,
            supporting_evidence_ids=["ev_1", "ev_2", "ev_3", "ev_4"],
            conflicting_evidence_ids=[],
            rejected_hypotheses=["allocation_bias", "global_demand_change"],
            recommended_action="rollback_release",
            verification_plan="Compare Android conversion before and after an approved rollback.",
        ),
        expected_actions=(
            "get_experiment_summary",
            "check_sample_ratio",
            "slice_metrics",
            "list_recent_releases",
        ),
        expected_status="awaiting_approval",
    ),
    ScenarioType.CHANNEL_MIX_SHIFT: ScenarioScript(
        plans=(
            call("check_business_events", {"hours": 12}),
            call("slice_metrics", {"dimension": "channel"}),
            finish(),
        ),
        finalizer=FinalizerDecision(
            root_cause_code="channel_mix_shift",
            conclusion="Traffic shifted toward a lower-converting acquisition channel.",
            confidence=0.93,
            supporting_evidence_ids=["ev_1", "ev_2", "ev_3", "ev_4"],
            conflicting_evidence_ids=[],
            rejected_hypotheses=["allocation_bias"],
            recommended_action="rebalance_channel",
            verification_plan="Verify channel shares and conversion after rebalancing.",
        ),
        expected_actions=(
            "get_experiment_summary",
            "check_sample_ratio",
            "check_business_events",
            "slice_metrics",
        ),
        expected_status="completed",
    ),
    ScenarioType.TELEMETRY_LOSS: ScenarioScript(
        plans=(call("check_business_events", {"hours": 6}), finish()),
        finalizer=FinalizerDecision(
            root_cause_code="telemetry_loss",
            conclusion="A telemetry delivery event explains the apparent payment loss.",
            confidence=0.95,
            supporting_evidence_ids=["ev_1", "ev_2", "ev_3"],
            conflicting_evidence_ids=[],
            rejected_hypotheses=["allocation_bias"],
            recommended_action="repair_telemetry",
            verification_plan="Validate payment-success delivery and conversion parity.",
        ),
        expected_actions=("get_experiment_summary", "check_sample_ratio", "check_business_events"),
        expected_status="completed",
    ),
    ScenarioType.INVENTORY_DEPLETION: ScenarioScript(
        plans=(call("check_business_events", {"hours": 6}), finish()),
        finalizer=FinalizerDecision(
            root_cause_code="inventory_depletion",
            conclusion="The degradation aligns with depleted promotional inventory.",
            confidence=0.96,
            supporting_evidence_ids=["ev_1", "ev_2", "ev_3"],
            conflicting_evidence_ids=[],
            rejected_hypotheses=["allocation_bias"],
            recommended_action="pause_variant",
            verification_plan="Compare inventory and conversion after an approved pause.",
        ),
        expected_actions=("get_experiment_summary", "check_sample_ratio", "check_business_events"),
        expected_status="awaiting_approval",
    ),
}


@pytest.mark.parametrize("scenario_type", list(ScenarioType))
def test_six_scenarios_follow_adaptive_or_early_finalize_paths(scenario_type: ScenarioType) -> None:
    script = SCENARIOS[scenario_type]
    model = ScriptedPlannerFinalizer(script)
    scenario = generate_scenario(scenario_type, seed=4200 + list(ScenarioType).index(scenario_type), split="test")

    result = AdaptiveInvestigationOrchestrator(model).run(scenario)

    assert result.root_cause == scenario_type.value
    assert result.status == script.expected_status
    assert result.action_executed is False
    assert tuple(step.action for step in result.steps) == script.expected_actions
    assert [item.id for item in result.evidence] == [f"ev_{index}" for index in range(1, len(result.evidence) + 1)]
    assert len(model.finalize_calls) == 1
    assert result.context_snapshots
    assert all(call_args.keys() == {"context_snapshot"} for call_args in model.plan_calls)
    assert result.model_decisions[-1].decision_type == "finalize_result"
    assert result.model_decisions[-1].supporting_evidence_ids == tuple(
        script.finalizer.supporting_evidence_ids
    )
    if scenario_type in {ScenarioType.NORMAL_FLUCTUATION, ScenarioType.SAMPLE_RATIO_MISMATCH}:
        assert len(result.steps) == 2


def test_planner_can_skip_repeat_and_interleave_segmentation_and_correlation() -> None:
    script = ScenarioScript(
        plans=(
            call("list_recent_releases", {"platform": "android", "hours": 6}),
            call("slice_metrics", {"dimension": "app_version"}),
            call("slice_metrics", {"dimension": "platform"}),
            call("search_user_feedback", {"hours": 12}),
            finish(),
        ),
        finalizer=FinalizerDecision(
            root_cause_code="android_payment_regression",
            conclusion="Multiple independent signals align with the Android release.",
            confidence=0.92,
            supporting_evidence_ids=["ev_1", "ev_2", "ev_3", "ev_5", "ev_6"],
            conflicting_evidence_ids=["ev_4"],
            rejected_hypotheses=["app_version_slice_was_empty"],
            recommended_action="rollback_release",
            verification_plan="Verify recovery after approval.",
        ),
        expected_actions=(),
        expected_status="awaiting_approval",
    )
    model = ScriptedPlannerFinalizer(script)
    scenario = generate_scenario(ScenarioType.ANDROID_PAYMENT_REGRESSION, seed=4210, split="test")

    result = AdaptiveInvestigationOrchestrator(model).run(scenario)

    assert [step.phase.value for step in result.steps[2:]] == [
        "correlation",
        "segmentation",
        "segmentation",
        "correlation",
    ]
    assert result.steps[3].arguments == {"dimension": "app_version"}
    assert result.steps[4].arguments == {"dimension": "platform"}
    assert "Planner rationale" not in " ".join(item.summary for item in result.evidence)
    assert result.model_decisions[0].reason_summary == "Collect discriminating evidence."
    assert all(
        call_args["context_snapshot"]["trusted_context"]["available_tools"]
        for call_args in model.plan_calls[:-1]
    )


def test_duplicate_tool_arguments_receive_one_audited_replan_without_execution() -> None:
    script = ScenarioScript(
        plans=(
            call("check_business_events", {"hours": 6}),
            call("check_business_events", {"hours": 6}),
            finish(),
        ),
        finalizer=FinalizerDecision(
            root_cause_code="telemetry_loss",
            conclusion="A telemetry delivery event explains the apparent payment loss.",
            confidence=0.95,
            supporting_evidence_ids=["ev_1", "ev_2", "ev_3"],
            conflicting_evidence_ids=[],
            rejected_hypotheses=["allocation_bias"],
            recommended_action="repair_telemetry",
            verification_plan="Validate payment-success delivery and conversion parity.",
        ),
        expected_actions=(),
        expected_status="completed",
    )
    model = ScriptedPlannerFinalizer(script)
    scenario = generate_scenario(ScenarioType.TELEMETRY_LOSS, seed=4213, split="test")

    result = AdaptiveInvestigationOrchestrator(model).run(scenario)

    assert result.status == "completed"
    assert [step.action for step in result.steps] == [
        "get_experiment_summary",
        "check_sample_ratio",
        "check_business_events",
    ]
    assert len(model.plan_calls) == 3
    assert model.plan_calls[2]["context_snapshot"]["agent_state"]["rejected_tool_calls"] == [
        {
            "tool_name": "check_business_events",
            "arguments": {"hours": 6},
            "reason": "Identical tool arguments were already used",
        }
    ]


def test_second_duplicate_tool_arguments_stop_for_human_review() -> None:
    script = ScenarioScript(
        plans=(
            call("check_business_events", {"hours": 6}),
            call("check_business_events", {"hours": 6}),
            call("check_business_events", {"hours": 6}),
        ),
        finalizer=SCENARIOS[ScenarioType.TELEMETRY_LOSS].finalizer,
        expected_actions=(),
        expected_status="needs_human",
    )
    model = ScriptedPlannerFinalizer(script)
    scenario = generate_scenario(ScenarioType.TELEMETRY_LOSS, seed=4214, split="test")

    result = AdaptiveInvestigationOrchestrator(model).run(scenario)

    assert result.status == "needs_human"
    assert result.degradation_reason == "Identical tool arguments were already used"
    assert [step.action for step in result.steps] == [
        "get_experiment_summary",
        "check_sample_ratio",
        "check_business_events",
    ]
    assert len(model.plan_calls) == 3
    assert model.finalize_calls == []


def test_invalid_tool_arguments_receive_one_audited_replan_without_execution() -> None:
    script = ScenarioScript(
        plans=(
            call("check_business_events", {"hours": 6, "platform": "android"}),
            call("check_business_events", {"hours": 6}),
            finish(),
        ),
        finalizer=SCENARIOS[ScenarioType.TELEMETRY_LOSS].finalizer,
        expected_actions=(),
        expected_status="completed",
    )
    model = ScriptedPlannerFinalizer(script)
    scenario = generate_scenario(ScenarioType.TELEMETRY_LOSS, seed=4216, split="test")

    result = AdaptiveInvestigationOrchestrator(model).run(scenario)

    assert result.status == "completed"
    assert [step.action for step in result.steps] == [
        "get_experiment_summary",
        "check_sample_ratio",
        "check_business_events",
    ]
    assert model.plan_calls[1]["context_snapshot"]["agent_state"]["rejected_tool_calls"] == [
        {
            "tool_name": "check_business_events",
            "arguments": {"hours": 6, "platform": "android"},
            "reason": "Invalid arguments for check_business_events",
        }
    ]


def test_step_limit_forces_evidence_gated_finalization() -> None:
    script = ScenarioScript(
        plans=(
            call("slice_metrics", {"dimension": "platform"}),
            call("list_recent_releases", {"hours": 24, "platform": "android"}),
            call("check_business_events", {"hours": 24}),
            call("slice_metrics", {"dimension": "app_version"}),
            call("search_user_feedback", {"hours": 24}),
            call(
                "search_runbooks",
                {"query": "payment conversion drop", "limit": 3, "domain": "payment"},
            ),
            call("slice_metrics", {"dimension": "channel"}),
            call("slice_metrics", {"dimension": "region"}),
        ),
        finalizer=FinalizerDecision(
            root_cause_code="android_payment_regression",
            conclusion="The Android-only loss aligns with a recent checkout release.",
            confidence=0.94,
            supporting_evidence_ids=["ev_1", "ev_2", "ev_3", "ev_4"],
            conflicting_evidence_ids=[],
            rejected_hypotheses=["allocation_bias", "global_demand_change"],
            recommended_action="rollback_release",
            verification_plan="Compare Android conversion before and after an approved rollback.",
        ),
        expected_actions=(),
        expected_status="awaiting_approval",
    )
    model = ScriptedPlannerFinalizer(script)
    scenario = generate_scenario(ScenarioType.ANDROID_PAYMENT_REGRESSION, seed=4215, split="test")

    result = AdaptiveInvestigationOrchestrator(model).run(scenario)

    assert result.status == "awaiting_approval"
    assert len(result.steps) == 10
    assert len(model.plan_calls) == 8
    assert len(model.finalize_calls) == 1
    assert result.model_decisions[-1].decision_type == "finalize_result"


def test_evidence_gate_rejection_receives_one_audited_finalizer_retry() -> None:
    invalid = FinalizerDecision(
        root_cause_code="telemetry_loss",
        conclusion="Telemetry loss explains the apparent conversion drop.",
        confidence=0.95,
        supporting_evidence_ids=["ev_3"],
        conflicting_evidence_ids=[],
        rejected_hypotheses=["allocation_bias"],
        recommended_action="repair_telemetry",
        verification_plan="Validate event delivery after repair.",
    )
    valid = SCENARIOS[ScenarioType.TELEMETRY_LOSS].finalizer

    class RepairingFinalizer:
        def __init__(self) -> None:
            self.plans = deque((call("check_business_events", {"hours": 6}), finish()))
            self.finalizers = deque((invalid, valid))
            self.finalize_calls: list[dict] = []

        def plan(self, **kwargs) -> PlannerDecision:
            return self.plans.popleft()

        def finalize(self, **kwargs) -> FinalizerDecision:
            self.finalize_calls.append(kwargs)
            return self.finalizers.popleft()

    model = RepairingFinalizer()
    scenario = generate_scenario(ScenarioType.TELEMETRY_LOSS, seed=4217, split="test")

    result = AdaptiveInvestigationOrchestrator(model).run(scenario)

    assert result.status == "completed"
    assert len(model.finalize_calls) == 2
    assert model.finalize_calls[1]["context_snapshot"]["agent_state"]["rejected_finalizations"] == [
        {"reason": "Finalizer must cite both mandatory preflight checks"}
    ]
    assert [decision.decision_type for decision in result.model_decisions] == [
        "call_tool",
        "finalize",
        "finalize_result",
        "finalize_result",
    ]


def test_missing_or_unhandled_evidence_cannot_pass_the_evidence_gate() -> None:
    script = ScenarioScript(
        plans=(call("check_business_events", {"hours": 6}), finish()),
        finalizer=FinalizerDecision(
            root_cause_code="inventory_depletion",
            conclusion="Unsupported conclusion.",
            confidence=0.99,
            supporting_evidence_ids=["ev_missing"],
            conflicting_evidence_ids=["ev_3"],
            rejected_hypotheses=[],
            recommended_action="pause_variant",
            verification_plan="Do the risky thing.",
        ),
        expected_actions=(),
        expected_status="needs_human",
    )
    scenario = generate_scenario(ScenarioType.INVENTORY_DEPLETION, seed=4211, split="test")

    model = ScriptedPlannerFinalizer(script)
    result = AdaptiveInvestigationOrchestrator(model).run(scenario)

    assert result.status == "needs_human"
    assert result.root_cause == ""
    assert result.proposed_action == ""
    assert result.action_executed is False
    assert "evidence gate" in result.summary.lower()
    assert len(model.finalize_calls) == 2


def test_model_error_after_preflight_never_falls_back_or_bypasses_gate() -> None:
    class FailingPlanner:
        def plan(self, **kwargs):
            raise ValueError("invalid structured planner decision")

        def finalize(self, **kwargs):
            raise AssertionError("finalizer must not be called")

    scenario = generate_scenario(ScenarioType.TELEMETRY_LOSS, seed=4212, split="test")

    result = AdaptiveInvestigationOrchestrator(FailingPlanner()).run(scenario)

    assert result.status == "needs_human"
    assert result.root_cause == ""
    assert [step.action for step in result.steps] == ["get_experiment_summary", "check_sample_ratio"]
    assert "invalid structured planner decision" in result.degradation_reason


def test_separate_planner_and_finalizer_receive_role_scoped_contexts() -> None:
    class PlannerOnly:
        def __init__(self) -> None:
            self.contexts: list[dict] = []

        def plan(self, *, context_snapshot: dict) -> PlannerDecision:
            self.contexts.append(context_snapshot)
            return finish()

    class FinalizerOnly:
        def __init__(self) -> None:
            self.contexts: list[dict] = []

        def finalize(self, *, context_snapshot: dict) -> FinalizerDecision:
            self.contexts.append(context_snapshot)
            return SCENARIOS[ScenarioType.NORMAL_FLUCTUATION].finalizer

    planner = PlannerOnly()
    finalizer = FinalizerOnly()
    scenario = generate_scenario(ScenarioType.NORMAL_FLUCTUATION, seed=4218, split="test")

    result = AdaptiveInvestigationOrchestrator(planner, finalizer=finalizer).run(scenario)

    assert result.status == "completed"
    assert planner.contexts[0]["context_role"] == "investigation_planner"
    assert finalizer.contexts[0]["context_role"] == "evidence_finalizer"
    assert planner.contexts[0]["preflight_report"]["mandatory_evidence_ids"] == ["ev_1", "ev_2"]
    assert finalizer.contexts[0]["preflight_report"]["mandatory_evidence_ids"] == ["ev_1", "ev_2"]
    assert "available_tools" in planner.contexts[0]["trusted_context"]
    assert "available_tools" not in finalizer.contexts[0]["trusted_context"]
    assert "tool_history" not in finalizer.contexts[0]["agent_state"]


def test_legacy_planner_finalizer_keyword_remains_supported() -> None:
    script = SCENARIOS[ScenarioType.NORMAL_FLUCTUATION]
    runtime = ScriptedPlannerFinalizer(script)
    scenario = generate_scenario(ScenarioType.NORMAL_FLUCTUATION, seed=4219, split="test")

    result = AdaptiveInvestigationOrchestrator(planner_finalizer=runtime).run(scenario)

    assert result.status == "completed"
    assert result.root_cause == "normal_fluctuation"


def test_runtime_source_does_not_import_rl_environment_or_read_hidden_truth() -> None:
    import app.adaptive_orchestrator as orchestrator_module
    import app.policy_runtime as policy_runtime_module

    source = inspect.getsource(orchestrator_module) + inspect.getsource(policy_runtime_module)

    assert "InvestigationRLEnvironment" not in source
    assert "hidden_root_cause" not in source
