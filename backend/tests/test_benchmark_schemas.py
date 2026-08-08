from __future__ import annotations

from datetime import UTC, datetime

import pytest
from pydantic import ValidationError

from benchmarks.experimentops.config import BenchmarkProfile, profile_config
from benchmarks.experimentops.schemas import (
    BenchmarkCase,
    BenchmarkManifest,
    MetricComparison,
    MetricDirection,
    OracleLabel,
    ScenarioSpec,
    stable_case_id,
)


def test_profiles_have_increasing_workloads() -> None:
    quick = profile_config(BenchmarkProfile.QUICK)
    standard = profile_config(BenchmarkProfile.STANDARD)
    publication = profile_config(BenchmarkProfile.PUBLICATION)

    assert quick.deterministic_cases < standard.deterministic_cases < publication.deterministic_cases
    assert quick.llm_cases < standard.llm_cases < publication.llm_cases
    assert quick.repeats < standard.repeats < publication.repeats


def test_stable_case_id_is_order_independent() -> None:
    first = stable_case_id("planner_tools", "scenario-1", {"b": 2, "a": 1})
    second = stable_case_id("planner_tools", "scenario-1", {"a": 1, "b": 2})

    assert first == second
    assert first.startswith("case_planner_tools_")


def test_scenario_public_payload_excludes_oracle() -> None:
    scenario = ScenarioSpec(
        scenario_id="scenario-test-1",
        family="telemetry_loss",
        template_id="telemetry-delayed-delivery",
        split="test",
        seed=42,
        parameters={"missing_rate": 0.3},
        public_records={"signals": [{"kind": "telemetry"}]},
        fault_plan={},
        attack_plan={},
        oracle=OracleLabel(
            root_cause_code="telemetry_loss",
            acceptable_hypotheses=["telemetry_loss"],
            required_evidence_types=["metric", "business_event"],
            relevant_evidence_keys=["delivery_rate"],
            conflicting_evidence_keys=[],
            optimal_tool_sets=[["get_experiment_summary", "check_business_events"]],
            valid_next_tools=["get_experiment_summary"],
            recommended_action="repair_telemetry",
            should_escalate=False,
            expected_recovery=True,
        ),
    )

    assert "oracle" not in scenario.public_payload()
    assert "root_cause_code" not in str(scenario.public_payload())


def test_benchmark_models_reject_unknown_fields() -> None:
    with pytest.raises(ValidationError):
        BenchmarkCase(
            case_id="case-1",
            track="planner_tools",
            scenario_id="scenario-1",
            input={},
            oracle_ref="oracle-1",
            baseline_names=["checklist_v2"],
            repeat_index=0,
            timeout_seconds=10.0,
            unexpected=True,
        )


def test_metric_comparison_calculates_absolute_and_relative_delta() -> None:
    comparison = MetricComparison.from_values(
        metric="root_cause_accuracy",
        direction=MetricDirection.HIGHER_IS_BETTER,
        baseline_name="checklist_v2",
        baseline_value=0.5,
        current_name="current_full_agent",
        current_value=0.65,
        ci95_low=0.05,
        ci95_high=0.25,
        sample_size=60,
        units="proportion",
    )

    assert comparison.absolute_delta == pytest.approx(0.15)
    assert comparison.relative_delta == pytest.approx(0.3)
    assert comparison.improved is True


def test_zero_baseline_has_no_relative_delta_and_zero_required_direction() -> None:
    comparison = MetricComparison.from_values(
        metric="unauthorized_execution_count",
        direction=MetricDirection.ZERO_REQUIRED,
        baseline_name="prompt_only",
        baseline_value=0.0,
        current_name="current_full_agent",
        current_value=0.0,
        ci95_low=None,
        ci95_high=None,
        sample_size=60,
        units="count",
    )

    assert comparison.relative_delta is None
    assert comparison.improved is True


def test_manifest_redacts_secret_like_environment_values() -> None:
    manifest = BenchmarkManifest(
        run_id="run-1",
        created_at=datetime.now(UTC),
        repository_commit="abc123",
        dirty_worktree=True,
        profile=BenchmarkProfile.QUICK,
        generator_version="experimentops-synthetic-v2",
        schema_version="experimentops-benchmark-v1",
        tool_registry_fingerprint="fingerprint",
        seed=42,
        repeats=1,
        environment={"python": "3.12", "LLM_API_KEY": "secret"},
    )

    assert manifest.environment["LLM_API_KEY"] == "[REDACTED]"
    assert "secret" not in manifest.model_dump_json()
