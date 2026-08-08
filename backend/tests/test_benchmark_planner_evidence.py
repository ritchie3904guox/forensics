from __future__ import annotations

from benchmarks.experimentops.generators.scenarios import generate_scenarios
from benchmarks.experimentops.tracks.evidence_finalizer import run_evidence_finalizer_track
from benchmarks.experimentops.tracks.planner_tools import run_planner_tools_track


def test_planner_track_compares_checklist_with_current_governance() -> None:
    scenarios = generate_scenarios(split="test", count=12, seed=42)

    result = run_planner_tools_track(scenarios)

    assert result.name == "planner_tools"
    assert result.status == "passed"
    assert {item.metric for item in result.comparisons} >= {
        "executable_call_rate",
        "unauthorized_selection_rate",
    }
    assert all(item.baseline_name == "ungoverned_catalog" for item in result.comparisons)
    assert all(item.current_name == "current_capability_and_safety_gate" for item in result.comparisons)


def test_evidence_track_uses_current_evidence_gate_and_reports_delta() -> None:
    result = run_evidence_finalizer_track(case_count=12, seed=42)

    assert result.name == "evidence_finalizer"
    assert result.status == "passed"
    by_name = {item.metric: item for item in result.comparisons}
    assert by_name["invalid_finalization_block_rate"].current_value == 1.0
    assert by_name["invalid_finalization_block_rate"].absolute_delta > 0
    assert by_name["valid_finalization_accept_rate"].current_value == 1.0
