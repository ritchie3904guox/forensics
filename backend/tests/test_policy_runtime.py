from __future__ import annotations

from pathlib import Path

from app.agentic_rl import DiagnosticAction
from app.experiment_domain import ScenarioType
from app.model_backend import ModelStructureError, ModelTrace
from app.policy_runtime import DeepSeekDiagnosticPolicy, LLMToolDecision, InvestigationPolicyRouter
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


def test_invalid_llm_decision_enters_needs_human_without_heuristic_fallback() -> None:
    scenario = generate_scenario(ScenarioType.INVENTORY_DEPLETION, seed=3602, split="test")

    class InvalidLLMPolicy:
        def select_action(self, state):
            raise ValueError("Invalid structured decision")

    router = InvestigationPolicyRouter(llm_policy=InvalidLLMPolicy())
    result = router.run("llm", scenario)

    assert result.status == "needs_human"
    assert result.root_cause == ""
    assert result.policy_requested == "llm"
    assert result.policy_used == "llm"
    assert result.degraded is True
    assert result.steps == ()
    assert result.evidence == ()
    assert "invalid structured decision" in result.degradation_reason.lower()


def test_model_backend_structure_failure_enters_needs_human() -> None:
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

    result = InvestigationPolicyRouter(model_backend=FailingBackend()).run("llm", scenario)

    assert result.status == "needs_human"
    assert result.policy_used == "llm"
    assert result.root_cause == ""
    assert "structured validation" in result.degradation_reason.lower()


def test_contextual_llm_policy_uses_evidence_and_dynamic_tool_arguments() -> None:
    scenario = generate_scenario(ScenarioType.ANDROID_PAYMENT_REGRESSION, seed=3603, split="test")

    class ContextualLLMPolicy:
        def __init__(self) -> None:
            self.calls: list[dict] = []
            self.actions = iter(
                [
                    LLMToolDecision(DiagnosticAction.GET_SUMMARY, {}, "Establish the anomaly magnitude."),
                    LLMToolDecision(DiagnosticAction.CHECK_SAMPLE_RATIO, {}, "Exclude allocation bias."),
                    LLMToolDecision(
                        DiagnosticAction.SLICE_METRICS,
                        {"dimension": "app_version"},
                        "Check whether a version-specific regression explains the decline.",
                    ),
                    LLMToolDecision(
                        DiagnosticAction.SLICE_METRICS,
                        {"dimension": "platform"},
                        "The version slice was inconclusive, so localize by platform next.",
                    ),
                    LLMToolDecision(
                        DiagnosticAction.LIST_RELEASES,
                        {"platform": "android", "hours": 12},
                        "Compare the Android release timeline after finding a version signal.",
                    ),
                    LLMToolDecision(DiagnosticAction.FINALIZE, {}, "Enough independent evidence was collected."),
                ]
            )

        def select_decision(self, **kwargs):
            self.calls.append(kwargs)
            return next(self.actions)

    policy = ContextualLLMPolicy()
    result = InvestigationPolicyRouter(llm_policy=policy).run("llm", scenario)

    assert result.policy_used == "llm"
    assert result.status == "awaiting_approval"
    assert result.steps[2].arguments == {"dimension": "app_version"}
    assert result.steps[3].arguments == {"dimension": "platform"}
    assert result.steps[4].arguments == {"platform": "android", "hours": 12}
    assert policy.calls[2]["evidence"]
    assert "evidence_summary" in policy.calls[2]["context"]


def test_deepseek_policy_receives_evidence_context_and_validates_arguments() -> None:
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
                            "content": '{"action":"slice_metrics","arguments":{"dimension":"channel"},"reason":"Check whether traffic quality changed."}'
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
    decision = policy.select_decision(
        state=(0.0,) * 12,
        budget_remaining=10.5,
        max_steps=10,
        completed_steps=(),
        evidence=(),
        context={"evidence_summary": "ev_1:metric: treatment conversion decreased"},
    )

    assert decision.action == DiagnosticAction.SLICE_METRICS
    assert decision.arguments == {"dimension": "channel"}
    assert client.request is not None
    assert "evidence_context" in client.request["messages"][1]["content"]
