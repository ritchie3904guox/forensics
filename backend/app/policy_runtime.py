from __future__ import annotations

from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any, Callable

from app.adaptive_orchestrator import (
    AdaptiveInvestigationOrchestrator,
    EvidenceFinalizer,
    InvestigationPlanner,
    InvestigationRuntimeCheckpoint,
    ModelEvidenceFinalizer,
    ModelInvestigationPlanner,
    ModelPlannerFinalizer,
    PlannerFinalizer,
)
from app.agentic_rl import DiagnosticAction, IQLPlannerFinalizer, IQLPolicy
from app.experiment_data import ExperimentData
from app.investigation_agent import InvestigationAgent, InvestigationResult
from app.model_backend import (
    ModelBackend,
    ModelBackendConfig,
    OpenAICompatibleBackend,
)


@dataclass(frozen=True)
class LLMToolDecision:
    """Deprecated Step-5 contract retained only for import compatibility."""

    action: DiagnosticAction
    arguments: dict[str, Any]
    reason: str


class ModelDiagnosticPolicy(ModelPlannerFinalizer):
    """Compatibility name for the adaptive structured Planner/Finalizer client."""

    def __init__(
        self,
        *,
        api_key: str,
        api_base: str = "https://api.deepseek.com",
        model: str = "deepseek-chat",
        provider: str = "deepseek",
        timeout_seconds: float = 20.0,
        max_transport_retries: int = 2,
        backend: ModelBackend | None = None,
        client: Any | None = None,
    ):
        resolved_backend = backend or OpenAICompatibleBackend(
            ModelBackendConfig(
                provider=provider,
                api_key=api_key,
                api_base=api_base,
                model=model,
                timeout_seconds=timeout_seconds,
                max_transport_retries=max_transport_retries,
            ),
            client=client,
        )
        super().__init__(resolved_backend)


class DeepSeekDiagnosticPolicy(ModelDiagnosticPolicy):
    """Compatibility name for callers using the default DeepSeek provider profile."""


class InvestigationPolicyRouter:
    def __init__(
        self,
        *,
        iql_checkpoint: Path | None = None,
        iql_policy: IQLPolicy | None = None,
        llm_policy: PlannerFinalizer | None = None,
        llm_planner: InvestigationPlanner | None = None,
        llm_finalizer: EvidenceFinalizer | None = None,
        llm_api_key: str = "",
        llm_api_base: str = "https://api.deepseek.com",
        llm_model: str = "deepseek-chat",
        llm_provider: str = "deepseek",
        llm_timeout_seconds: float = 20.0,
        llm_max_transport_retries: int = 2,
        model_backend: ModelBackend | None = None,
        knowledge_index: Any | None = None,
    ):
        self.iql_checkpoint = iql_checkpoint
        self.iql_policy = iql_policy
        self.llm_policy = llm_policy
        self.llm_planner = llm_planner
        self.llm_finalizer = llm_finalizer
        self.llm_api_key = llm_api_key
        self.llm_api_base = llm_api_base
        self.llm_model = llm_model
        self.llm_provider = llm_provider
        self.llm_timeout_seconds = llm_timeout_seconds
        self.llm_max_transport_retries = llm_max_transport_retries
        self.model_backend = model_backend
        self.knowledge_index = knowledge_index

    def run(
        self,
        requested_policy: str,
        scenario: ExperimentData,
        *,
        recalled_memories: tuple[tuple[str, str], ...] = (),
        trace_scope: str = "investigation",
        resume_checkpoint: InvestigationRuntimeCheckpoint | dict[str, Any] | None = None,
        checkpoint_callback: Callable[[InvestigationRuntimeCheckpoint], None] | None = None,
    ) -> InvestigationResult:
        if requested_policy == "heuristic":
            result = InvestigationAgent(knowledge_index=self.knowledge_index).run(
                scenario,
                recalled_memories=recalled_memories,
            )
            return replace(result, policy_requested="heuristic", policy_used="heuristic")
        if requested_policy == "iql":
            return self._run_iql_compatibility_path(scenario, recalled_memories)
        if requested_policy != "llm":
            raise ValueError(f"Unknown agent policy: {requested_policy}")

        try:
            planner, finalizer = self._resolve_llm_roles()
        except Exception as exc:
            return self._model_failure(str(exc), steps=(), evidence=(), budget_remaining=12.0)

        configured: set[int] = set()
        for component in (planner, finalizer):
            if id(component) in configured:
                continue
            configured.add(id(component))
            trace_setter = getattr(component, "set_trace_scope", None)
            if callable(trace_setter):
                trace_setter(trace_scope)
        result = AdaptiveInvestigationOrchestrator(
            planner,
            finalizer=finalizer,
            knowledge_index=self.knowledge_index,
        ).run(
            scenario,
            recalled_memories=recalled_memories,
            resume_checkpoint=resume_checkpoint,
            checkpoint_callback=checkpoint_callback,
        )
        if self.llm_api_key and result.degradation_reason:
            result = replace(
                result,
                degradation_reason=result.degradation_reason.replace(self.llm_api_key, "[redacted]"),
            )
        return replace(result, policy_requested="llm", policy_used="llm")

    def _run_iql_compatibility_path(
        self,
        scenario: ExperimentData,
        recalled_memories: tuple[tuple[str, str], ...],
    ) -> InvestigationResult:
        try:
            if self.iql_policy is None:
                if self.iql_checkpoint is None or not self.iql_checkpoint.exists():
                    raise FileNotFoundError("IQL checkpoint is not available")
                self.iql_policy = IQLPolicy.load(self.iql_checkpoint)
            planner_finalizer = IQLPlannerFinalizer(self.iql_policy)
            result = AdaptiveInvestigationOrchestrator(
                planner_finalizer,
                knowledge_index=self.knowledge_index,
            ).run(
                scenario,
                recalled_memories=recalled_memories,
            )
            return replace(result, policy_requested="iql", policy_used="iql")
        except Exception as exc:
            fallback = InvestigationAgent(knowledge_index=self.knowledge_index).run(
                scenario,
                recalled_memories=recalled_memories,
            )
            return replace(
                fallback,
                policy_requested="iql",
                policy_used="heuristic",
                degraded=True,
                degradation_reason=str(exc)[:500],
            )

    def _resolve_llm_roles(self) -> tuple[InvestigationPlanner, EvidenceFinalizer]:
        if self.llm_policy is not None:
            return self.llm_policy, self.llm_policy
        if (self.llm_planner is None) != (self.llm_finalizer is None):
            raise ValueError("Both llm_planner and llm_finalizer are required when roles are injected separately")
        if self.llm_planner is not None and self.llm_finalizer is not None:
            return self.llm_planner, self.llm_finalizer

        backend = self.model_backend or OpenAICompatibleBackend(
            ModelBackendConfig(
                provider=self.llm_provider,
                api_key=self.llm_api_key,
                api_base=self.llm_api_base,
                model=self.llm_model,
                timeout_seconds=self.llm_timeout_seconds,
                max_transport_retries=self.llm_max_transport_retries,
            )
        )
        self.llm_planner = ModelInvestigationPlanner(backend)
        self.llm_finalizer = ModelEvidenceFinalizer(backend)
        return self.llm_planner, self.llm_finalizer

    @staticmethod
    def _model_failure(
        reason: str,
        *,
        steps: tuple[Any, ...],
        evidence: tuple[Any, ...],
        budget_remaining: float,
    ) -> InvestigationResult:
        return InvestigationResult(
            status="needs_human",
            root_cause="",
            confidence=0.0,
            proposed_action="",
            action_executed=False,
            summary="The required model backend failed; human intervention is required.",
            budget_remaining=budget_remaining,
            steps=steps,
            evidence=evidence,
            policy_requested="llm",
            policy_used="llm",
            degraded=True,
            degradation_reason=reason[:500],
        )
