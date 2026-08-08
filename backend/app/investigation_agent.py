from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from typing import Any

from app.experiment_data import ExperimentData
from app.experiment_tools import ScenarioGateway, ToolObservation, execute_tool
from app.tool_registry import InvestigationAuditPhase, default_tool_registry


InvestigationPhase = InvestigationAuditPhase


def tools_for_phase(phase: InvestigationPhase) -> set[str]:
    return {
        spec.name
        for spec in default_tool_registry().catalog()
        if spec.model_callable and spec.read_only and phase in spec.phase_tags
    }


@dataclass(frozen=True)
class AgentEvidence:
    id: str
    evidence_type: str
    summary: str
    payload: dict[str, Any]


@dataclass(frozen=True)
class InvestigationStep:
    sequence: int
    phase: InvestigationPhase
    action: str
    arguments: dict[str, Any]
    observation: str
    evidence_id: str
    cost: float
    budget_remaining: float
    batch_id: str


@dataclass(frozen=True)
class InvestigationModelDecision:
    sequence: int
    decision_type: str
    current_focus: str
    reason_summary: str
    tool_name: str = ""
    tool_arguments: dict[str, Any] = field(default_factory=dict)
    expected_signal: str = ""
    supporting_evidence_ids: tuple[str, ...] = ()
    conflicting_evidence_ids: tuple[str, ...] = ()
    provider: str = ""
    model: str = ""
    trace_id: str = ""
    attempt_count: int = 0
    request_ids: tuple[str, ...] = ()
    repair_attempted: bool = False
    error_type: str = ""


@dataclass(frozen=True)
class InvestigationHypothesis:
    code: str
    statement: str
    status: str
    confidence: float


@dataclass(frozen=True)
class InvestigationContextSnapshot:
    sequence: int
    decision_sequence: int
    payload: dict[str, Any]
    digest: str
    serialized_characters: int


@dataclass(frozen=True)
class InvestigationResult:
    status: str
    root_cause: str
    confidence: float
    proposed_action: str
    action_executed: bool
    summary: str
    budget_remaining: float
    steps: tuple[InvestigationStep, ...]
    evidence: tuple[AgentEvidence, ...]
    policy_requested: str = "heuristic"
    policy_used: str = "heuristic"
    degraded: bool = False
    degradation_reason: str = ""
    model_decisions: tuple[InvestigationModelDecision, ...] = ()
    context_snapshots: tuple[InvestigationContextSnapshot, ...] = ()
    hypotheses: tuple[InvestigationHypothesis, ...] = ()


@dataclass
class ContextEnvelope:
    evidence_character_budget: int = 1200
    _evidence: list[tuple[str, str, str]] = field(default_factory=list)

    def add_evidence(self, evidence_id: str, evidence_type: str, summary: str) -> None:
        self._evidence.append((evidence_id, evidence_type, summary))

    def for_policy(self) -> dict[str, Any]:
        entries = [f"{evidence_id}:{kind}:{summary}" for evidence_id, kind, summary in self._evidence]
        joined = " | ".join(entries)
        if len(joined) > self.evidence_character_budget:
            labels = ",".join(f"{evidence_id}:{kind}" for evidence_id, kind, _ in self._evidence)
            prefix = f"Compacted evidence [{labels}] "
            remaining = max(0, self.evidence_character_budget - len(prefix))
            joined = prefix + joined[-remaining:] if remaining else prefix[: self.evidence_character_budget]
        return {
            "evidence_ids": [evidence_id for evidence_id, _, _ in self._evidence],
            "evidence_summary": joined[: self.evidence_character_budget],
        }


class InvestigationAgent:
    def __init__(self, *, budget: float = 12.0, knowledge_index: Any | None = None):
        self.initial_budget = budget
        self.knowledge_index = knowledge_index

    def run(
        self,
        scenario: ExperimentData,
        *,
        recalled_memories: tuple[tuple[str, str], ...] = (),
    ) -> InvestigationResult:
        gateway = ScenarioGateway(scenario, self.knowledge_index)
        budget = self.initial_budget
        steps: list[InvestigationStep] = []
        evidence: list[AgentEvidence] = []
        context = ContextEnvelope()
        for memory_id, memory_text in recalled_memories:
            context.add_evidence(memory_id, "historical_memory", memory_text)

        def record(
            phase: InvestigationPhase,
            action: str,
            arguments: dict[str, Any],
            observation: ToolObservation,
            batch_id: str,
        ) -> None:
            nonlocal budget
            if action not in tools_for_phase(phase):
                raise ValueError(f"Tool {action} is not available during {phase}")
            if observation.cost > budget:
                raise RuntimeError("Investigation budget exhausted")
            budget -= observation.cost
            evidence_id = f"ev_{len(evidence) + 1}"
            item = AgentEvidence(evidence_id, observation.evidence_type, observation.summary, observation.payload)
            evidence.append(item)
            context.add_evidence(evidence_id, item.evidence_type, item.summary)
            steps.append(
                InvestigationStep(
                    sequence=len(steps) + 1,
                    phase=phase,
                    action=action,
                    arguments=arguments,
                    observation=observation.summary,
                    evidence_id=evidence_id,
                    cost=observation.cost,
                    budget_remaining=budget,
                    batch_id=batch_id,
                )
            )

        summary_observation = execute_tool(gateway, "get_experiment_summary", {})
        record(InvestigationPhase.TRIAGE, "get_experiment_summary", {}, summary_observation, "triage-1")
        comparison = summary_observation.payload["comparison"]
        ratio_observation = execute_tool(gateway, "check_sample_ratio", {})
        record(InvestigationPhase.DATA_QUALITY, "check_sample_ratio", {}, ratio_observation, "quality-1")
        if ratio_observation.payload["mismatch"]:
            return self._result(
                "completed",
                "sample_ratio_mismatch",
                0.98,
                "repair_allocation",
                budget,
                steps,
                evidence,
                "Control and treatment allocation materially differs from the expected ratio.",
            )
        if not comparison["significant"] and abs(comparison["relative_change"]) < 0.05:
            return self._result(
                "completed",
                "normal_fluctuation",
                0.9,
                "continue_observation",
                budget,
                steps,
                evidence,
                "The observed change is within expected random variation after allocation quality passed.",
            )

        slice_arguments = {"dimension": "platform"}
        slice_observation = execute_tool(gateway, "slice_metrics", slice_arguments)
        record(InvestigationPhase.SEGMENTATION, "slice_metrics", slice_arguments, slice_observation, "segment-1")

        correlation_calls = [
            ("list_recent_releases", {"platform": "android", "hours": 6}),
            ("search_user_feedback", {"hours": 6}),
            ("check_business_events", {"hours": 6}),
        ]
        with ThreadPoolExecutor(max_workers=len(correlation_calls)) as executor:
            futures = [executor.submit(execute_tool, gateway, action, arguments) for action, arguments in correlation_calls]
            observations = [future.result() for future in futures]
        for (action, arguments), observation in zip(correlation_calls, observations, strict=True):
            record(InvestigationPhase.CORRELATION, action, arguments, observation, "correlation-1")

        release_items = observations[0].payload["items"]
        business_items = observations[2].payload["items"]
        signal_types = {item["signal_type"] for item in business_items}
        if release_items and slice_observation.payload["items"]:
            return self._result(
                "awaiting_approval",
                "android_payment_regression",
                0.94,
                "rollback_release",
                budget,
                steps,
                evidence,
                "Android conversion degradation aligns with the recent checkout release and user feedback.",
            )
        if "inventory" in signal_types:
            return self._result(
                "awaiting_approval",
                "inventory_depletion",
                0.96,
                "pause_variant",
                budget,
                steps,
                evidence,
                "The treatment funnel degradation aligns with depleted promotional inventory.",
            )
        if "telemetry" in signal_types:
            return self._result(
                "completed",
                "telemetry_loss",
                0.95,
                "repair_telemetry",
                budget,
                steps,
                evidence,
                "The apparent conversion loss is explained by payment-success telemetry delivery loss.",
            )
        if "channel" in signal_types:
            return self._result(
                "completed",
                "channel_mix_shift",
                0.93,
                "rebalance_channel",
                budget,
                steps,
                evidence,
                "Treatment traffic shifted toward a lower-converting acquisition channel.",
            )
        runbook_arguments = {
            "query": "支付转化显著下降，但分流、发布、反馈和业务事件均无明确根因",
            "limit": 2,
        }
        runbook_observation = execute_tool(gateway, "search_runbooks", runbook_arguments)
        record(
            InvestigationPhase.CORRELATION,
            "search_runbooks",
            runbook_arguments,
            runbook_observation,
            "correlation-rag-1",
        )
        return self._result(
            "completed",
            "needs_human_analysis",
            0.35,
            "create_work_item",
            budget,
            steps,
            evidence,
            f"Automated diagnostics were inconclusive. {context.for_policy()['evidence_summary']}",
        )

    @staticmethod
    def _result(
        status: str,
        root_cause: str,
        confidence: float,
        proposed_action: str,
        budget: float,
        steps: list[InvestigationStep],
        evidence: list[AgentEvidence],
        summary: str,
    ) -> InvestigationResult:
        return InvestigationResult(
            status=status,
            root_cause=root_cause,
            confidence=confidence,
            proposed_action=proposed_action,
            action_executed=False,
            summary=summary,
            budget_remaining=budget,
            steps=tuple(steps),
            evidence=tuple(evidence),
        )
