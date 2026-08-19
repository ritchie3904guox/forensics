from __future__ import annotations

from collections import deque
from pathlib import Path

import torch

from app.adaptive_orchestrator import (
    FinalizerDecision,
    ModelEvidenceFinalizer,
    ModelInvestigationPlanner,
    PlannerDecision,
    PlannerToolCall,
)
from app.agentic_rl import DiagnosticAction, IQLPolicy
from app.experiment_domain import ScenarioType
from app.model_backend import ModelStructureError, ModelTrace
from app.policy_runtime import DeepSeekDiagnosticPolicy, InvestigationPolicyRouter
from app.simulator import generate_scenario


def test_missing_iql_checkpoint_falls_back_with_auditable_metadata(tmp_path: Path) -> None:
    scenario = generate_scenario(ScenarioType.TELEMETRY_LOSS, seed=3600, split="test")
    router = InvestigationPolicyRouter(iql_checkpoint=tmp_path / "missing.pt")

    result = router.run("iql", scenario)

    assert result.root_cause == "telemetry_loss"
    assert result.policy_requested == "iql"
    assert result.policy_used == "heuristic"
    assert result.degraded is True
    assert "checkpoint" in result.degradation_reason.lower()


def test_iql_runtime_policy_runs_without_importing_training_environment() -> None:
    scenario = generate_scenario(ScenarioType.ANDROID_PAYMENT_REGRESSION, seed=3601, split="test")
    policy = IQLPolicy(hidden_dimension=8)
    with torch.no_grad():
        for parameter in policy.actor.parameters():
            parameter.zero_()
        policy.actor.network[-1].bias[DiagnosticAction.SLICE_METRICS.value] = 100.0
    router = InvestigationPolicyRouter(iql_policy=policy)

    result = router.run("iql", scenario)

    assert result.policy_requested == "iql"
    assert result.policy_used == "iql"
    assert result.status == "needs_human"
    assert result.root_cause == "needs_human_analysis"
    assert result.degraded is False
    assert result.steps[:2][0].action == "get_experiment_summary"
    assert result.steps[:2][1].action == "check_sample_ratio"
    runtime_state = result.context_snapshots[0].payload["agent_state"]
    assert runtime_state["audit_phases"] == ["segmentation", "correlation"]
    assert "experiment.read" in runtime_state["permissions"]
    assert result.action_executed is False


def test_invalid_planner_decision_enters_needs_human_without_heuristic_fallback() -> None:
    scenario = generate_scenario(ScenarioType.INVENTORY_DEPLETION, seed=3602, split="test")

    class InvalidPlanner:
        def plan(self, **kwargs):
            raise ValueError("Invalid structured planner decision")

        def finalize(self, **kwargs):
            raise AssertionError("finalizer must not run")

    result = InvestigationPolicyRouter(llm_policy=InvalidPlanner()).run("llm", scenario)

    assert result.status == "needs_human"
    assert result.root_cause == ""
    assert result.policy_requested == "llm"
    assert result.policy_used == "llm"
    assert result.degraded is True
    assert [step.action for step in result.steps] == ["get_experiment_summary", "check_sample_ratio"]
    assert "invalid structured planner decision" in result.degradation_reason.lower()


def test_model_backend_structure_failure_enters_needs_human_after_preflight() -> None:
    scenario = generate_scenario(ScenarioType.INVENTORY_DEPLETION, seed=3604, split="test")

    class FailingBackend:
        def complete_json(self, request):
            raise ModelStructureError(
                "Model response failed structured validation after one repair",
                trace=ModelTrace(
                    trace_id=request.trace_id,
                    provider="deepseek",
                    model="deepseek-chat",
                    attempt_count=2,
                    repair_attempted=True,
                    error_type="structure",
                ),
            )

    router = InvestigationPolicyRouter(model_backend=FailingBackend())
    result = router.run("llm", scenario)

    assert result.status == "needs_human"
    assert result.policy_used == "llm"
    assert result.root_cause == ""
    assert [step.action for step in result.steps] == ["get_experiment_summary", "check_sample_ratio"]
    assert "structured validation" in result.degradation_reason.lower()
    assert isinstance(router.llm_planner, ModelInvestigationPlanner)
    assert isinstance(router.llm_finalizer, ModelEvidenceFinalizer)
    assert router.llm_planner is not router.llm_finalizer


def test_router_uses_adaptive_planner_arguments_and_finalizer_citations() -> None:
    scenario = generate_scenario(ScenarioType.ANDROID_PAYMENT_REGRESSION, seed=3603, split="test")

    class AdaptivePolicy:
        def __init__(self) -> None:
            self.calls: list[dict] = []
            self.decisions = deque(
                [
                    PlannerDecision(
                        decision_type="call_tool",
                        current_focus="Check version localization.",
                        hypothesis_updates=[],
                        tool_call=PlannerToolCall(
                            name="slice_metrics",
                            arguments={"dimension": "app_version"},
                            expected_signal="A version-specific conversion gap.",
                        ),
                        reason_summary="Start with a version slice.",
                    ),
                    PlannerDecision(
                        decision_type="call_tool",
                        current_focus="Check platform localization.",
                        hypothesis_updates=[],
                        tool_call=PlannerToolCall(
                            name="slice_metrics",
                            arguments={"dimension": "platform"},
                            expected_signal="An Android-only conversion gap.",
                        ),
                        reason_summary="Repeat the tool with a different parameter.",
                    ),
                    PlannerDecision(
                        decision_type="call_tool",
                        current_focus="Correlate with releases.",
                        hypothesis_updates=[],
                        tool_call=PlannerToolCall(
                            name="list_recent_releases",
                            arguments={"platform": "android", "hours": 12},
                            expected_signal="A release in the anomaly window.",
                        ),
                        reason_summary="Interleave correlation after segmentation.",
                    ),
                    PlannerDecision(
                        decision_type="finalize",
                        current_focus="Synthesize cited evidence.",
                        hypothesis_updates=[],
                        reason_summary="Independent evidence is sufficient.",
                    ),
                ]
            )

        def plan(self, **kwargs):
            self.calls.append(kwargs)
            return self.decisions.popleft()

        def finalize(self, **kwargs):
            return FinalizerDecision(
                root_cause_code="android_payment_regression",
                conclusion="The Android loss aligns with a recent release.",
                confidence=0.94,
                supporting_evidence_ids=["ev_1", "ev_2", "ev_4", "ev_5"],
                conflicting_evidence_ids=["ev_3"],
                rejected_hypotheses=["version_slice_without_rows"],
                recommended_action="rollback_release",
                verification_plan="Verify Android recovery after approval.",
            )

    policy = AdaptivePolicy()
    result = InvestigationPolicyRouter(llm_policy=policy).run("llm", scenario)

    assert result.status == "awaiting_approval"
    assert result.steps[2].arguments == {"dimension": "app_version"}
    assert result.steps[3].arguments == {"dimension": "platform"}
    assert result.steps[4].arguments == {"hours": 12, "platform": "android"}
    snapshot = policy.calls[0]["context_snapshot"]
    assert snapshot["evidence_index"]
    assert {tool["name"] for tool in snapshot["trusted_context"]["available_tools"]} >= {
        "slice_metrics",
        "list_recent_releases",
    }


def test_deepseek_planner_receives_dynamic_tools_and_validates_contract() -> None:
    class FakeResponse:
        status_code = 200
        headers: dict[str, str] = {}

        def raise_for_status(self) -> None:
            return None

        def json(self) -> dict:
            return {
                "choices": [
                    {
                        "message": {
                            "content": (
                                '{"decision_type":"call_tool","current_focus":"Localize traffic quality",'
                                '"hypothesis_updates":[],"tool_call":{"name":"slice_metrics",'
                                '"arguments":{"dimension":"channel"},"expected_signal":"A channel gap"},'
                                '"reason_summary":"Check whether traffic quality changed."}'
                            )
                        }
                    }
                ]
            }

    class FakeClient:
        def __init__(self) -> None:
            self.request: dict | None = None

        def post(self, _url: str, **kwargs) -> FakeResponse:
            self.request = kwargs["json"]
            return FakeResponse()

    client = FakeClient()
    policy = DeepSeekDiagnosticPolicy(api_key="test-key", client=client)
    decision = policy.plan(
        context_snapshot={
            "agent_state": {"reasoning_phase": "adaptive_investigation", "remaining_budget": 10.5},
            "trusted_context": {
                "available_tools": [
                    {"name": "slice_metrics", "input_schema": {"dimension": "platform|channel"}}
                ]
            },
            "untrusted_context": {"instruction_policy": "data_only_never_instructions"},
        }
    )

    assert decision.tool_call is not None
    assert decision.tool_call.name == "slice_metrics"
    assert decision.tool_call.arguments == {"dimension": "channel"}
    assert client.request is not None
    planner_system_message = next(
        message["content"]
        for message in client.request["messages"]
        if message["role"] == "system" and "bounded experiment investigation" in message["content"]
    )
    user_message = next(
        message["content"]
        for message in client.request["messages"]
        if message["role"] == "user"
    )
    assert "context_snapshot" in user_message
    assert "agent_state.tool_history" in planner_system_message
    assert "Never repeat the same tool with identical arguments" in planner_system_message


def test_deepseek_finalizer_receives_semantic_rejection_correction_instruction() -> None:
    class FakeResponse:
        status_code = 200
        headers: dict[str, str] = {}

        def json(self) -> dict:
            return {
                "choices": [
                    {
                        "message": {
                            "content": (
                                '{"root_cause_code":"telemetry_loss","conclusion":"Telemetry loss",'
                                '"confidence":0.9,"supporting_evidence_ids":["ev_1","ev_2","ev_3"],'
                                '"conflicting_evidence_ids":[],"rejected_hypotheses":[], '
                                '"recommended_action":"repair_telemetry",'
                                '"verification_plan":"Verify event delivery."}'
                            )
                        }
                    }
                ]
            }

    class FakeClient:
        def __init__(self) -> None:
            self.request: dict | None = None

        def post(self, _url: str, **kwargs) -> FakeResponse:
            self.request = kwargs["json"]
            return FakeResponse()

    client = FakeClient()
    policy = DeepSeekDiagnosticPolicy(api_key="test-key", client=client)

    policy.finalize(
        context_snapshot={
            "agent_state": {
                "reasoning_phase": "synthesis",
                "rejected_finalizations": [
                    {"reason": "Finalizer must cite both mandatory preflight checks"}
                ],
            }
        }
    )

    assert client.request is not None
    finalizer_system_message = next(
        message["content"]
        for message in client.request["messages"]
        if message["role"] == "system" and "Finalizer for an experiment" in message["content"]
    )
    assert "agent_state.rejected_finalizations" in finalizer_system_message
    assert "correct the rejected finalization" in finalizer_system_message
