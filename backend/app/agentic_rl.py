from __future__ import annotations

from dataclasses import dataclass
from enum import IntEnum
from hashlib import sha256
import json
from pathlib import Path
from typing import Any, Mapping, Sequence

import torch
from torch import nn

from app.adaptive_orchestrator import FinalizerDecision, PlannerDecision, PlannerToolCall
from app.investigation_ledger import InvestigationLifecycle, InvestigationReasoningPhase
from app.tool_registry import (
    AgentState,
    AuthorizedToolCall,
    CapabilityResolver,
    InvestigationAuditPhase,
    SafetyGate,
    ToolCallRecord,
    default_tool_registry,
)


CHECKPOINT_FORMAT = "experimentops-governed-iql"
CHECKPOINT_FORMAT_VERSION = 2
STATE_SCHEMA_VERSION = "governed-agent-state-v1"
ACTION_SCHEMA_VERSION = "capability-resolved-tools-v1"


class DiagnosticAction(IntEnum):
    GET_SUMMARY = 0
    QUERY_FUNNEL_METRICS = 1
    CHECK_SAMPLE_RATIO = 2
    SLICE_METRICS = 3
    LIST_RELEASES = 4
    SEARCH_FEEDBACK = 5
    CHECK_BUSINESS_EVENTS = 6
    SEARCH_RUNBOOKS = 7

    @property
    def tool_name(self) -> str:
        return ACTION_NAMES[self.value]

    @classmethod
    def from_tool_name(cls, tool_name: str) -> DiagnosticAction:
        try:
            return cls(ACTION_NAMES.index(tool_name))
        except ValueError as exc:
            raise ValueError(f"Tool is outside the IQL action schema: {tool_name}") from exc


ACTION_NAMES = (
    "get_experiment_summary",
    "query_funnel_metrics",
    "check_sample_ratio",
    "slice_metrics",
    "list_recent_releases",
    "search_user_feedback",
    "check_business_events",
    "search_runbooks",
)
_EVIDENCE_TYPES = (
    "allocation",
    "business_event",
    "feedback",
    "metric",
    "release",
    "runbook",
    "segment",
)
_LIFECYCLES = tuple(InvestigationLifecycle)
_REASONING_PHASES = tuple(InvestigationReasoningPhase)
_AUDIT_PHASES = tuple(InvestigationAuditPhase)

STATE_FEATURE_NAMES = (
    *(f"lifecycle:{item.value}" for item in _LIFECYCLES),
    *(f"reasoning_phase:{item.value}" for item in _REASONING_PHASES),
    *(f"audit_phase:{item.value}" for item in _AUDIT_PHASES),
    "remaining_budget_ratio",
    "permission_coverage_ratio",
    *(f"completed:{name}" for name in ACTION_NAMES),
    *(f"called:{name}" for name in ACTION_NAMES),
    *(f"needed_evidence:{name}" for name in _EVIDENCE_TYPES),
    *(f"available:{name}" for name in ACTION_NAMES),
)


class IncompatibleCheckpointError(ValueError):
    pass


@dataclass(frozen=True)
class EncodedPolicyState:
    vector: tuple[float, ...]
    action_mask: tuple[bool, ...]
    available_tool_names: tuple[str, ...]


@dataclass(frozen=True)
class PolicyArgumentContext:
    slice_dimension: str = "platform"
    hours: int = 6
    platform: str | None = None
    runbook_query: str = "experiment metric anomaly investigation guidance"
    runbook_domain: str | None = None
    runbook_limit: int = 3

    def __post_init__(self) -> None:
        if self.slice_dimension not in {"platform", "channel", "region", "app_version"}:
            raise ValueError("Unsupported controlled slice dimension")
        if not 1 <= self.hours <= 168:
            raise ValueError("Controlled time window must be between 1 and 168 hours")
        if self.platform not in {None, "android", "ios", "web"}:
            raise ValueError("Unsupported controlled platform")
        if not self.runbook_query.strip():
            raise ValueError("Controlled runbook query must not be empty")
        if self.runbook_domain not in {None, "payment", "inventory", "allocation", "telemetry", "acquisition"}:
            raise ValueError("Unsupported controlled runbook domain")
        if not 1 <= self.runbook_limit <= 10:
            raise ValueError("Controlled runbook limit must be between 1 and 10")


class ControlledToolArgumentParser:
    """Maps an action type to bounded arguments; learned outputs never provide arguments."""

    def arguments_for(
        self,
        action: DiagnosticAction,
        context: PolicyArgumentContext | None = None,
    ) -> dict[str, Any]:
        context = context or PolicyArgumentContext()
        arguments: dict[str, Any]
        if action in {
            DiagnosticAction.GET_SUMMARY,
            DiagnosticAction.QUERY_FUNNEL_METRICS,
            DiagnosticAction.CHECK_SAMPLE_RATIO,
        }:
            arguments = {}
        elif action is DiagnosticAction.SLICE_METRICS:
            arguments = {"dimension": context.slice_dimension}
        elif action is DiagnosticAction.LIST_RELEASES:
            arguments = {"hours": context.hours, "platform": context.platform}
        elif action in {DiagnosticAction.SEARCH_FEEDBACK, DiagnosticAction.CHECK_BUSINESS_EVENTS}:
            arguments = {"hours": context.hours}
        else:
            arguments = {
                "query": context.runbook_query,
                "domain": context.runbook_domain,
                "limit": context.runbook_limit,
            }
        return default_tool_registry().require(action.tool_name).validate_arguments(arguments)


def _registry_fingerprint() -> str:
    payload = [spec.prompt_payload() for spec in default_tool_registry().catalog()]
    serialized = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return sha256(serialized.encode("utf-8")).hexdigest()


def _mask_for_names(available_tool_names: Sequence[str]) -> tuple[bool, ...]:
    available = set(available_tool_names)
    unknown = available.difference(ACTION_NAMES)
    if unknown:
        raise ValueError(f"Capability candidates are outside the IQL action schema: {sorted(unknown)}")
    return tuple(name in available for name in ACTION_NAMES)


def _encode(
    *,
    lifecycle: str,
    reasoning_phase: str,
    audit_phases: set[str],
    remaining_budget: float,
    permissions: set[str],
    completed_actions: set[str],
    called_actions: set[str],
    needed_evidence_types: set[str],
    action_mask: tuple[bool, ...],
) -> tuple[float, ...]:
    all_permissions = {
        permission
        for spec in default_tool_registry().catalog()
        for permission in spec.required_permissions
    }
    permission_ratio = len(permissions.intersection(all_permissions)) / max(1, len(all_permissions))
    values = (
        *(float(lifecycle == item.value) for item in _LIFECYCLES),
        *(float(reasoning_phase == item.value) for item in _REASONING_PHASES),
        *(float(item.value in audit_phases) for item in _AUDIT_PHASES),
        min(1.0, max(0.0, remaining_budget / 12.0)),
        permission_ratio,
        *(float(name in completed_actions) for name in ACTION_NAMES),
        *(float(name in called_actions) for name in ACTION_NAMES),
        *(float(name in needed_evidence_types) for name in _EVIDENCE_TYPES),
        *(float(item) for item in action_mask),
    )
    if len(values) != len(STATE_FEATURE_NAMES):
        raise AssertionError("Governed state encoder does not match its declared schema")
    return tuple(values)


def build_policy_state(
    state: AgentState,
    resolver: CapabilityResolver | None = None,
) -> EncodedPolicyState:
    resolver = resolver or CapabilityResolver(default_tool_registry())
    available_names = tuple(spec.name for spec in resolver.resolve(state))
    action_mask = _mask_for_names(available_names)
    vector = _encode(
        lifecycle=state.lifecycle.value,
        reasoning_phase=state.reasoning_phase.value,
        audit_phases={state.audit_phase.value},
        remaining_budget=state.remaining_budget,
        permissions=set(state.permissions),
        completed_actions=set(state.completed_actions),
        called_actions={item.tool_name for item in state.tool_history},
        needed_evidence_types=set(state.needed_evidence_types),
        action_mask=action_mask,
    )
    return EncodedPolicyState(vector, action_mask, available_names)


def policy_state_from_context(context_snapshot: Mapping[str, Any]) -> EncodedPolicyState:
    state = dict(context_snapshot.get("agent_state") or {})
    trusted = dict(context_snapshot.get("trusted_context") or {})
    tools = list(trusted.get("available_tools") or [])
    available_names = tuple(str(item["name"]) for item in tools)
    action_mask = _mask_for_names(available_names)
    phase_tags = set(state.get("audit_phases") or []) or {
        str(tag)
        for item in tools
        for tag in item.get("phase_tags", [])
    }
    history = list(state.get("tool_history") or [])
    vector = _encode(
        lifecycle=str(state.get("lifecycle", InvestigationLifecycle.RUNNING.value)),
        reasoning_phase=str(state.get("reasoning_phase", InvestigationReasoningPhase.ADAPTIVE_INVESTIGATION.value)),
        audit_phases=phase_tags or {str(state.get("audit_phase", InvestigationAuditPhase.RESOLUTION.value))},
        remaining_budget=float(state.get("remaining_budget", 0.0)),
        permissions=set(state.get("permissions") or []),
        completed_actions=set(state.get("completed_actions") or []),
        called_actions={str(item.get("tool_name", "")) for item in history},
        needed_evidence_types=set(state.get("needed_evidence_types") or []),
        action_mask=action_mask,
    )
    return EncodedPolicyState(vector, action_mask, available_names)


class _MLP(nn.Module):
    def __init__(self, input_dimension: int, output_dimension: int, hidden_dimension: int):
        super().__init__()
        self.network = nn.Sequential(
            nn.Linear(input_dimension, hidden_dimension),
            nn.ReLU(),
            nn.Linear(hidden_dimension, hidden_dimension),
            nn.ReLU(),
            nn.Linear(hidden_dimension, output_dimension),
        )

    def forward(self, values: torch.Tensor) -> torch.Tensor:
        return self.network(values)


class IQLPolicy:
    """Runtime-only actor constrained by the Capability Resolver action mask."""

    def __init__(self, hidden_dimension: int = 64):
        self.state_dimension = len(STATE_FEATURE_NAMES)
        self.action_dimension = len(ACTION_NAMES)
        self.hidden_dimension = hidden_dimension
        self.actor = _MLP(self.state_dimension, self.action_dimension, hidden_dimension)
        self.actor.eval()

    def select_action(
        self,
        state: tuple[float, ...],
        action_mask: tuple[bool, ...],
    ) -> DiagnosticAction:
        if len(state) != self.state_dimension:
            raise ValueError("State vector does not match the governed state schema")
        if len(action_mask) != self.action_dimension:
            raise ValueError("Action mask does not match the governed action schema")
        if not any(action_mask):
            raise ValueError("Capability Resolver returned no IQL candidate actions")
        with torch.no_grad():
            logits = self.actor(torch.tensor([state], dtype=torch.float32)).squeeze(0)
            mask = torch.tensor(action_mask, dtype=torch.bool)
            selected_index = int(torch.argmax(logits.masked_fill(~mask, float("-inf"))).item())
        return DiagnosticAction(selected_index)

    def select_tool(
        self,
        state: AgentState,
        *,
        arguments: PolicyArgumentContext | None = None,
        resolver: CapabilityResolver | None = None,
        parser: ControlledToolArgumentParser | None = None,
        safety_gate: SafetyGate | None = None,
    ) -> AuthorizedToolCall:
        resolver = resolver or CapabilityResolver(default_tool_registry())
        encoded = build_policy_state(state, resolver)
        action = self.select_action(encoded.vector, encoded.action_mask)
        parsed = (parser or ControlledToolArgumentParser()).arguments_for(action, arguments)
        return (safety_gate or SafetyGate(default_tool_registry())).authorize(
            state,
            action.tool_name,
            parsed,
        )

    def checkpoint_metadata(self) -> dict[str, Any]:
        return {
            "format": CHECKPOINT_FORMAT,
            "format_version": CHECKPOINT_FORMAT_VERSION,
            "state_schema_version": STATE_SCHEMA_VERSION,
            "action_schema_version": ACTION_SCHEMA_VERSION,
            "state_features": list(STATE_FEATURE_NAMES),
            "action_names": list(ACTION_NAMES),
            "tool_registry_fingerprint": _registry_fingerprint(),
        }

    def save(self, path: Path) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        torch.save(
            {
                "metadata": self.checkpoint_metadata(),
                "hidden_dimension": self.hidden_dimension,
                "actor_state_dict": self.actor.state_dict(),
            },
            path,
        )

    @classmethod
    def load(cls, path: Path) -> IQLPolicy:
        payload = torch.load(path, map_location="cpu", weights_only=True)
        metadata = payload.get("metadata")
        if not isinstance(metadata, dict):
            raise IncompatibleCheckpointError("Legacy IQL checkpoint has no governed protocol metadata")
        expected = cls().checkpoint_metadata()
        checks = (
            ("format", "checkpoint format"),
            ("format_version", "checkpoint format version"),
            ("state_schema_version", "state schema"),
            ("action_schema_version", "action schema"),
            ("state_features", "state feature schema"),
            ("action_names", "action names"),
            ("tool_registry_fingerprint", "tool registry fingerprint"),
        )
        for key, label in checks:
            if metadata.get(key) != expected[key]:
                raise IncompatibleCheckpointError(f"Incompatible IQL {label}")
        try:
            policy = cls(hidden_dimension=int(payload["hidden_dimension"]))
            policy.actor.load_state_dict(payload["actor_state_dict"])
        except (KeyError, TypeError, RuntimeError, ValueError) as exc:
            raise IncompatibleCheckpointError("Invalid governed IQL checkpoint payload") from exc
        policy.actor.eval()
        return policy


class IQLPlannerFinalizer:
    """Adapter that uses IQL for tool choice while lifecycle stopping remains deterministic."""

    def __init__(self, policy: IQLPolicy, *, max_tool_calls: int = 4):
        self.policy = policy
        self.max_tool_calls = max_tool_calls
        self._tool_calls = 0
        self._trace_scope = "investigation"
        self._parser = ControlledToolArgumentParser()

    def set_trace_scope(self, trace_scope: str) -> None:
        self._trace_scope = trace_scope
        self._tool_calls = 0

    def plan(self, *, context_snapshot: dict[str, Any]) -> PlannerDecision:
        encoded = policy_state_from_context(context_snapshot)
        if self._tool_calls >= self.max_tool_calls or not any(encoded.action_mask):
            return PlannerDecision(
                decision_type="finalize",
                current_focus="Hand the collected governed evidence to the deterministic safe finalizer.",
                hypothesis_updates=[],
                tool_call=None,
                reason_summary="The external investigation controller reached its bounded stopping condition.",
            )
        action = self.policy.select_action(encoded.vector, encoded.action_mask)
        arguments = self._parser.arguments_for(action, self._argument_context(context_snapshot, action))
        self._tool_calls += 1
        return PlannerDecision(
            decision_type="call_tool",
            current_focus=f"Collect the next capability-resolved {action.tool_name} observation.",
            hypothesis_updates=[],
            tool_call=PlannerToolCall(
                name=action.tool_name,
                arguments=arguments,
                expected_signal="A governed observation that reduces the current evidence gap.",
            ),
            reason_summary="The masked actor selected one read-only candidate exposed by the runtime.",
        )

    def finalize(self, *, context_snapshot: dict[str, Any]) -> FinalizerDecision:
        evidence_ids = [
            str(item["evidence_id"])
            for item in context_snapshot.get("evidence_index", [])
        ]
        trusted = dict(context_snapshot.get("trusted_context") or {})
        conflicting_ids = [
            str(item["evidence_id"])
            for item in trusted.get("conflicting_evidence", [])
        ]
        hypotheses = list(trusted.get("conflicting_hypotheses") or [])
        rejected = [str(item.get("hypothesis_id", "unresolved_conflict")) for item in hypotheses]
        supporting = [item for item in evidence_ids if item not in set(conflicting_ids)] or evidence_ids[:1]
        return FinalizerDecision(
            root_cause_code="needs_human_analysis",
            conclusion="The tool-selection policy collected evidence but does not infer or execute a production resolution.",
            confidence=0.25,
            supporting_evidence_ids=supporting,
            conflicting_evidence_ids=conflicting_ids,
            rejected_hypotheses=rejected,
            recommended_action="create_work_item",
            verification_plan="Have an analyst resolve remaining hypotheses before any separately approved action.",
        )

    def model_metadata(self) -> dict[str, Any]:
        return {
            "provider": "offline_iql",
            "model": f"{ACTION_SCHEMA_VERSION}:{STATE_SCHEMA_VERSION}",
            "trace_id": f"{self._trace_scope}:iql",
            "attempt_count": 1,
        }

    @staticmethod
    def _argument_context(
        context_snapshot: Mapping[str, Any],
        action: DiagnosticAction,
    ) -> PolicyArgumentContext:
        history = list((context_snapshot.get("agent_state") or {}).get("tool_history") or [])
        prior = [item for item in history if item.get("tool_name") == action.tool_name]
        if action is DiagnosticAction.SLICE_METRICS:
            used = {str(item.get("arguments", {}).get("dimension", "")) for item in prior}
            dimension = next(
                (item for item in ("platform", "app_version", "channel", "region") if item not in used),
                "platform",
            )
            return PolicyArgumentContext(slice_dimension=dimension)
        hours = min(168, 6 * (len(prior) + 1))
        return PolicyArgumentContext(hours=hours)
