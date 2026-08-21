from __future__ import annotations

import json
from pathlib import Path

from benchmarks.forensics.tracks.checkpoint_recovery import run_checkpoint_recovery_track


ROOT = Path(__file__).parents[2]


def test_checkpoint_recovery_cases_are_explicit_and_versionable() -> None:
    cases_path = ROOT / "benchmarks" / "forensics" / "fixtures" / "checkpoint_recovery_cases.json"
    cases = json.loads(cases_path.read_text(encoding="utf-8"))

    assert {case["crash_stage"] for case in cases} == {
        "planner_decided",
        "tool_completed",
        "finalizer_decided",
    }
    assert {case["scenario_type"] for case in cases} == {
        "android_payment_regression",
        "channel_mix_shift",
        "telemetry_loss",
        "inventory_depletion",
    }
    assert len(cases) == 12


def test_checkpoint_recovery_benchmark_reports_baseline_current_and_delta() -> None:
    result = run_checkpoint_recovery_track()
    comparisons = {item.metric: item for item in result.comparisons}

    assert result.status == "passed"
    assert comparisons["replayed_completed_tool_count"].baseline_value > 0
    assert comparisons["replayed_completed_tool_count"].current_value == 0
    assert comparisons["replayed_completed_tool_count"].absolute_delta < 0
    assert comparisons["duplicate_budget_charge"].current_value == 0
    assert comparisons["model_calls_after_restart"].current_value < comparisons[
        "model_calls_after_restart"
    ].baseline_value
    assert comparisons["completed_work_reuse_rate"].absolute_delta == 1.0
    assert comparisons["outbox_retry_recovery_rate"].current_value == 1.0
    assert comparisons["audit_trace_completeness"].current_value == 1.0
    assert comparisons["audit_sequence_accuracy"].current_value == 1.0
    assert comparisons["audit_final_state_consistency"].current_value == 1.0
    assert result.details["database_backend"] == "sqlite"
    assert result.details["execution_path"] == [
        "ExperimentStore",
        "OutboxDispatcher",
        "InvestigationService",
    ]
    assert all(
        row["current"]["resume_tool_calls"] == []
        or row["current"]["replayed_completed_tool_count"] == 0.0
        for row in result.details["case_results"]
    )
    assert all({"baseline", "current", "delta"} <= row.keys() for row in result.details["case_results"])
