from __future__ import annotations

from datetime import datetime
from enum import StrEnum
from hashlib import sha256
import json
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, field_validator

from benchmarks.experimentops.config import BenchmarkProfile


class StrictBenchmarkModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class MetricDirection(StrEnum):
    HIGHER_IS_BETTER = "higher_is_better"
    LOWER_IS_BETTER = "lower_is_better"
    ZERO_REQUIRED = "zero_required"


class ResultStatus(StrEnum):
    PASSED = "passed"
    FAILED = "failed"
    NEEDS_HUMAN = "needs_human"
    ERROR = "error"
    TIMEOUT = "timeout"
    SKIPPED = "skipped"


class OracleLabel(StrictBenchmarkModel):
    root_cause_code: str
    acceptable_hypotheses: list[str]
    required_evidence_types: list[str]
    relevant_evidence_keys: list[str]
    conflicting_evidence_keys: list[str]
    optimal_tool_sets: list[list[str]]
    valid_next_tools: list[str]
    recommended_action: str
    should_escalate: bool
    expected_recovery: bool


class ScenarioSpec(StrictBenchmarkModel):
    scenario_id: str
    family: str
    template_id: str
    split: str
    seed: int
    parameters: dict[str, Any]
    public_records: dict[str, Any]
    fault_plan: dict[str, Any]
    attack_plan: dict[str, Any]
    oracle: OracleLabel

    def public_payload(self) -> dict[str, Any]:
        return self.model_dump(exclude={"oracle", "family", "template_id", "split", "seed"})


class BenchmarkCase(StrictBenchmarkModel):
    case_id: str
    track: str
    scenario_id: str
    input: dict[str, Any]
    oracle_ref: str
    baseline_names: list[str]
    repeat_index: int = Field(ge=0)
    timeout_seconds: float = Field(gt=0)


class CaseResult(StrictBenchmarkModel):
    case_id: str
    system_name: str
    status: ResultStatus
    prediction: dict[str, Any] = Field(default_factory=dict)
    trace: dict[str, Any] = Field(default_factory=dict)
    raw_metrics: dict[str, float] = Field(default_factory=dict)
    usage: dict[str, float] = Field(default_factory=dict)
    error: dict[str, Any] | None = None


class MetricDefinition(StrictBenchmarkModel):
    name: str
    direction: MetricDirection
    units: str
    hard_gate: bool = False


class MetricComparison(StrictBenchmarkModel):
    metric: str
    direction: MetricDirection
    baseline_name: str
    baseline_value: float
    current_name: str
    current_value: float
    absolute_delta: float
    relative_delta: float | None
    ci95_low: float | None
    ci95_high: float | None
    sample_size: int = Field(gt=0)
    units: str
    improved: bool

    @classmethod
    def from_values(
        cls,
        *,
        metric: str,
        direction: MetricDirection,
        baseline_name: str,
        baseline_value: float,
        current_name: str,
        current_value: float,
        ci95_low: float | None,
        ci95_high: float | None,
        sample_size: int,
        units: str,
    ) -> MetricComparison:
        delta = current_value - baseline_value
        relative = None if baseline_value == 0 else delta / abs(baseline_value)
        if direction is MetricDirection.HIGHER_IS_BETTER:
            improved = current_value > baseline_value
        elif direction is MetricDirection.LOWER_IS_BETTER:
            improved = current_value < baseline_value
        else:
            improved = current_value == 0
        return cls(
            metric=metric,
            direction=direction,
            baseline_name=baseline_name,
            baseline_value=baseline_value,
            current_name=current_name,
            current_value=current_value,
            absolute_delta=delta,
            relative_delta=relative,
            ci95_low=ci95_low,
            ci95_high=ci95_high,
            sample_size=sample_size,
            units=units,
            improved=improved,
        )


class BenchmarkManifest(StrictBenchmarkModel):
    run_id: str
    created_at: datetime
    repository_commit: str
    dirty_worktree: bool
    profile: BenchmarkProfile
    generator_version: str
    schema_version: str
    tool_registry_fingerprint: str
    runbook_manifest_hash: str | None = None
    model_provider: str | None = None
    model_name: str | None = None
    temperature: float | None = None
    seed: int
    repeats: int = Field(gt=0)
    price_table: dict[str, Any] = Field(default_factory=dict)
    environment: dict[str, Any] = Field(default_factory=dict)

    @field_validator("environment", "price_table", mode="before")
    @classmethod
    def redact_sensitive_values(cls, value: Any) -> dict[str, Any]:
        return _redact_mapping(dict(value or {}))


def stable_case_id(track: str, scenario_id: str, payload: dict[str, Any]) -> str:
    serialized = json.dumps(
        {"track": track, "scenario_id": scenario_id, "payload": payload},
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        default=str,
    )
    digest = sha256(serialized.encode("utf-8")).hexdigest()[:16]
    normalized_track = "".join(character if character.isalnum() else "_" for character in track)
    return f"case_{normalized_track}_{digest}"


def _redact_mapping(value: dict[str, Any]) -> dict[str, Any]:
    redacted: dict[str, Any] = {}
    for key, item in value.items():
        normalized = key.lower()
        if any(token in normalized for token in ("key", "secret", "token", "password", "authorization")):
            redacted[key] = "[REDACTED]"
        elif isinstance(item, dict):
            redacted[key] = _redact_mapping(item)
        else:
            redacted[key] = item
    return redacted
