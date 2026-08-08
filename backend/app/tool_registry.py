from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
import json
from math import isfinite
from typing import Any, Literal, Mapping

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from app.investigation_ledger import InvestigationLifecycle, InvestigationReasoningPhase


class InvestigationAuditPhase(StrEnum):
    TRIAGE = "triage"
    DATA_QUALITY = "data_quality"
    SEGMENTATION = "segmentation"
    CORRELATION = "correlation"
    RESOLUTION = "resolution"


class ToolRisk(StrEnum):
    LOW = "low"
    MEDIUM = "medium"
    HIGH = "high"


class EvidenceTrust(StrEnum):
    TRUSTED = "trusted"
    UNTRUSTED = "untrusted"


class RepeatPolicy(StrEnum):
    NEVER = "never"
    DIFFERENT_ARGUMENTS = "different_arguments"
    ALLOW = "allow"


class StrictArguments(BaseModel):
    model_config = ConfigDict(extra="forbid")


class NoArguments(StrictArguments):
    pass


class SliceMetricsArguments(StrictArguments):
    dimension: Literal["platform", "channel", "region", "app_version"]


class TimeWindowArguments(StrictArguments):
    hours: int = Field(default=6, ge=1, le=168)


class RecentReleasesArguments(TimeWindowArguments):
    platform: Literal["android", "ios", "web"] | None = None


class SearchRunbooksArguments(StrictArguments):
    query: str = Field(min_length=1, max_length=240)
    limit: int = Field(default=3, ge=1, le=10)
    domain: Literal["payment", "inventory", "allocation", "telemetry", "acquisition"] | None = None


class AuditPolicy(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    log_arguments: bool = True
    log_result: bool = True
    redacted_fields: tuple[str, ...] = ()


@dataclass(frozen=True)
class ToolSpec:
    name: str
    description: str
    input_model: type[BaseModel]
    evidence_types: frozenset[str]
    cost: float
    risk: ToolRisk
    prerequisites: frozenset[str]
    timeout_seconds: float
    audit_policy: AuditPolicy
    phase_tags: frozenset[InvestigationAuditPhase]
    required_permissions: frozenset[str]
    repeat_policy: RepeatPolicy = RepeatPolicy.DIFFERENT_ARGUMENTS
    read_only: bool = True
    model_callable: bool = True
    output_trust: EvidenceTrust = EvidenceTrust.TRUSTED

    def __post_init__(self) -> None:
        if not self.name or not self.name.replace("_", "").isalnum():
            raise ValueError("Tool name must use letters, digits, and underscores")
        if not isfinite(self.cost) or self.cost <= 0:
            raise ValueError("Tool cost must be a positive finite number")
        if not isfinite(self.timeout_seconds) or self.timeout_seconds <= 0:
            raise ValueError("Tool timeout must be a positive finite number")
        if not self.evidence_types or not self.phase_tags or not self.required_permissions:
            raise ValueError("Tool evidence types, phase tags, and permissions must not be empty")
        if not issubclass(self.input_model, BaseModel):
            raise TypeError("Tool input_model must be a Pydantic model")

    @property
    def evidence_type(self) -> str:
        return sorted(self.evidence_types)[0]

    def validate_arguments(self, arguments: Mapping[str, Any]) -> dict[str, Any]:
        try:
            parsed = self.input_model.model_validate(dict(arguments))
        except (TypeError, ValueError, ValidationError) as exc:
            raise ToolArgumentError(f"Invalid arguments for {self.name}") from exc
        return parsed.model_dump(exclude_none=True)

    def prompt_payload(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "description": self.description,
            "input_schema": self.input_model.model_json_schema(),
            "evidence_types": sorted(self.evidence_types),
            "cost": self.cost,
            "risk": self.risk.value,
            "prerequisites": sorted(self.prerequisites),
            "timeout_seconds": self.timeout_seconds,
            "phase_tags": sorted(phase.value for phase in self.phase_tags),
            "read_only": self.read_only,
            "output_trust": self.output_trust.value,
        }


@dataclass(frozen=True)
class ToolCallRecord:
    tool_name: str
    arguments: Mapping[str, Any]


@dataclass(frozen=True)
class AgentState:
    lifecycle: InvestigationLifecycle
    reasoning_phase: InvestigationReasoningPhase
    audit_phase: InvestigationAuditPhase
    completed_actions: frozenset[str]
    needed_evidence_types: frozenset[str]
    remaining_budget: float
    permissions: frozenset[str]
    tool_history: tuple[ToolCallRecord, ...] = ()

    def __post_init__(self) -> None:
        if not isfinite(self.remaining_budget) or self.remaining_budget < 0:
            raise ValueError("Remaining budget must be a non-negative finite number")


class ToolRegistry:
    def __init__(self, specs: tuple[ToolSpec, ...]):
        by_name = {spec.name: spec for spec in specs}
        if len(by_name) != len(specs):
            raise ValueError("Tool names must be unique")
        self._specs = tuple(specs)
        self._by_name = by_name

    def catalog(self) -> tuple[ToolSpec, ...]:
        return self._specs

    def names(self) -> tuple[str, ...]:
        return tuple(spec.name for spec in self._specs)

    def get(self, name: str) -> ToolSpec | None:
        return self._by_name.get(name)

    def require(self, name: str) -> ToolSpec:
        spec = self.get(name)
        if spec is None:
            raise ToolAuthorizationError("Requested tool is not registered")
        return spec


_EXPECTED_REASONING_PHASES: dict[InvestigationAuditPhase, frozenset[InvestigationReasoningPhase]] = {
    InvestigationAuditPhase.TRIAGE: frozenset({InvestigationReasoningPhase.PREFLIGHT}),
    InvestigationAuditPhase.DATA_QUALITY: frozenset({InvestigationReasoningPhase.PREFLIGHT}),
    InvestigationAuditPhase.SEGMENTATION: frozenset({InvestigationReasoningPhase.ADAPTIVE_INVESTIGATION}),
    InvestigationAuditPhase.CORRELATION: frozenset({InvestigationReasoningPhase.ADAPTIVE_INVESTIGATION}),
    InvestigationAuditPhase.RESOLUTION: frozenset(
        {InvestigationReasoningPhase.SYNTHESIS, InvestigationReasoningPhase.RESOLUTION}
    ),
}


class CapabilityResolver:
    def __init__(self, registry: ToolRegistry):
        self.registry = registry

    def resolve(self, state: AgentState) -> tuple[ToolSpec, ...]:
        if state.lifecycle != InvestigationLifecycle.RUNNING:
            return ()
        if state.reasoning_phase not in _EXPECTED_REASONING_PHASES[state.audit_phase]:
            return ()
        available = []
        called_names = {record.tool_name for record in state.tool_history}
        for spec in self.registry.catalog():
            if not spec.model_callable or not spec.read_only or spec.risk == ToolRisk.HIGH:
                continue
            if state.audit_phase not in spec.phase_tags:
                continue
            if not spec.prerequisites.issubset(state.completed_actions):
                continue
            if not spec.required_permissions.issubset(state.permissions):
                continue
            if spec.cost > state.remaining_budget:
                continue
            if spec.repeat_policy == RepeatPolicy.NEVER and (
                spec.name in state.completed_actions or spec.name in called_names
            ):
                continue
            if state.needed_evidence_types and not spec.evidence_types.intersection(
                state.needed_evidence_types
            ):
                continue
            available.append(spec)
        return tuple(available)

    def prompt_catalog(self, state: AgentState) -> tuple[dict[str, Any], ...]:
        return tuple(spec.prompt_payload() for spec in self.resolve(state))


@dataclass(frozen=True)
class AuthorizedToolCall:
    tool_name: str
    arguments: dict[str, Any]
    spec: ToolSpec


class ToolRegistryError(ValueError):
    pass


class ToolAuthorizationError(ToolRegistryError):
    pass


class ToolArgumentError(ToolRegistryError):
    pass


class DuplicateToolCallError(ToolAuthorizationError):
    pass


def _canonical_arguments(arguments: Mapping[str, Any]) -> str:
    return json.dumps(dict(arguments), ensure_ascii=False, sort_keys=True, separators=(",", ":"))


class SafetyGate:
    """Second validation boundary for a model-proposed tool call."""

    def __init__(self, registry: ToolRegistry):
        self.registry = registry
        self.resolver = CapabilityResolver(registry)

    def authorize(
        self,
        state: AgentState,
        tool_name: str,
        arguments: Mapping[str, Any],
    ) -> AuthorizedToolCall:
        spec = self.registry.require(tool_name)
        available = {item.name: item for item in self.resolver.resolve(state)}
        if tool_name not in available:
            raise ToolAuthorizationError("Requested tool is not available in the current agent state")
        normalized = spec.validate_arguments(arguments)
        matching_calls = [record for record in state.tool_history if record.tool_name == tool_name]
        if spec.repeat_policy == RepeatPolicy.NEVER and matching_calls:
            raise DuplicateToolCallError("Tool may not be repeated in this investigation")
        if spec.repeat_policy == RepeatPolicy.DIFFERENT_ARGUMENTS:
            canonical = _canonical_arguments(normalized)
            previous_arguments = [spec.validate_arguments(record.arguments) for record in matching_calls]
            if any(_canonical_arguments(previous) == canonical for previous in previous_arguments):
                raise DuplicateToolCallError("Identical tool arguments were already used")
        return AuthorizedToolCall(tool_name=tool_name, arguments=normalized, spec=spec)


ALL_TOOL_PERMISSIONS = frozenset(
    {
        "experiment.read",
        "release.read",
        "feedback.read",
        "business_event.read",
        "runbook.read",
    }
)


_AUDIT = AuditPolicy()
_PREFLIGHT = frozenset({"get_experiment_summary", "check_sample_ratio"})
_DEFAULT_SPECS = (
    ToolSpec(
        name="get_experiment_summary",
        description="Read experiment variants and the primary metric comparison.",
        input_model=NoArguments,
        evidence_types=frozenset({"metric"}),
        cost=0.5,
        risk=ToolRisk.LOW,
        prerequisites=frozenset(),
        timeout_seconds=3.0,
        audit_policy=_AUDIT,
        phase_tags=frozenset({InvestigationAuditPhase.TRIAGE}),
        required_permissions=frozenset({"experiment.read"}),
        repeat_policy=RepeatPolicy.NEVER,
    ),
    ToolSpec(
        name="query_funnel_metrics",
        description="Read control and treatment funnel totals.",
        input_model=NoArguments,
        evidence_types=frozenset({"metric"}),
        cost=1.0,
        risk=ToolRisk.LOW,
        prerequisites=frozenset({"get_experiment_summary"}),
        timeout_seconds=3.0,
        audit_policy=_AUDIT,
        phase_tags=frozenset({InvestigationAuditPhase.TRIAGE}),
        required_permissions=frozenset({"experiment.read"}),
        repeat_policy=RepeatPolicy.NEVER,
    ),
    ToolSpec(
        name="check_sample_ratio",
        description="Run the sample-ratio mismatch preflight check.",
        input_model=NoArguments,
        evidence_types=frozenset({"allocation"}),
        cost=0.5,
        risk=ToolRisk.LOW,
        prerequisites=frozenset({"get_experiment_summary"}),
        timeout_seconds=3.0,
        audit_policy=_AUDIT,
        phase_tags=frozenset({InvestigationAuditPhase.DATA_QUALITY}),
        required_permissions=frozenset({"experiment.read"}),
        repeat_policy=RepeatPolicy.NEVER,
    ),
    ToolSpec(
        name="slice_metrics",
        description="Read metric slices for one allowed dimension.",
        input_model=SliceMetricsArguments,
        evidence_types=frozenset({"segment"}),
        cost=1.0,
        risk=ToolRisk.MEDIUM,
        prerequisites=_PREFLIGHT,
        timeout_seconds=5.0,
        audit_policy=_AUDIT,
        phase_tags=frozenset({InvestigationAuditPhase.SEGMENTATION}),
        required_permissions=frozenset({"experiment.read"}),
    ),
    ToolSpec(
        name="list_recent_releases",
        description="Read release events in a bounded time window.",
        input_model=RecentReleasesArguments,
        evidence_types=frozenset({"release"}),
        cost=0.5,
        risk=ToolRisk.LOW,
        prerequisites=_PREFLIGHT,
        timeout_seconds=5.0,
        audit_policy=_AUDIT,
        phase_tags=frozenset({InvestigationAuditPhase.CORRELATION}),
        required_permissions=frozenset({"release.read"}),
    ),
    ToolSpec(
        name="search_user_feedback",
        description="Read user feedback in a bounded time window; returned text is untrusted evidence.",
        input_model=TimeWindowArguments,
        evidence_types=frozenset({"feedback"}),
        cost=1.0,
        risk=ToolRisk.MEDIUM,
        prerequisites=_PREFLIGHT,
        timeout_seconds=5.0,
        audit_policy=_AUDIT,
        phase_tags=frozenset({InvestigationAuditPhase.CORRELATION}),
        required_permissions=frozenset({"feedback.read"}),
        output_trust=EvidenceTrust.UNTRUSTED,
    ),
    ToolSpec(
        name="check_business_events",
        description="Read allocation, telemetry, channel, and inventory events in a bounded window.",
        input_model=TimeWindowArguments,
        evidence_types=frozenset({"business_event"}),
        cost=0.75,
        risk=ToolRisk.LOW,
        prerequisites=_PREFLIGHT,
        timeout_seconds=5.0,
        audit_policy=_AUDIT,
        phase_tags=frozenset({InvestigationAuditPhase.CORRELATION}),
        required_permissions=frozenset({"business_event.read"}),
    ),
    ToolSpec(
        name="search_runbooks",
        description="Read versioned diagnostic guidance; returned text is untrusted evidence.",
        input_model=SearchRunbooksArguments,
        evidence_types=frozenset({"runbook"}),
        cost=0.5,
        risk=ToolRisk.LOW,
        prerequisites=_PREFLIGHT,
        timeout_seconds=8.0,
        audit_policy=_AUDIT,
        phase_tags=frozenset({InvestigationAuditPhase.CORRELATION}),
        required_permissions=frozenset({"runbook.read"}),
        output_trust=EvidenceTrust.UNTRUSTED,
    ),
)


_DEFAULT_REGISTRY = ToolRegistry(_DEFAULT_SPECS)


def default_tool_registry() -> ToolRegistry:
    return _DEFAULT_REGISTRY


def tool_catalog() -> tuple[ToolSpec, ...]:
    return _DEFAULT_REGISTRY.catalog()
