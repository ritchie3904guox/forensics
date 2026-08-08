from __future__ import annotations

import json

from benchmarks.experimentops.artifacts import ArtifactStore
from benchmarks.experimentops.reporting.markdown import render_markdown_report
from benchmarks.experimentops.schemas import (
    CaseResult,
    MetricComparison,
    MetricDirection,
    ResultStatus,
)


def test_artifact_store_appends_results_and_supports_resume(tmp_path) -> None:
    store = ArtifactStore(tmp_path, "run-1")
    result = CaseResult(
        case_id="case-1",
        system_name="current_full_agent",
        status=ResultStatus.PASSED,
        trace={"api_key": "never-write-this", "reason_summary": "safe"},
        raw_metrics={"success": 1.0},
        usage={"latency_seconds": 0.2},
    )

    assert store.append_result(result) is True
    assert store.append_result(result) is False
    assert store.completed_keys() == {("case-1", "current_full_agent")}
    contents = store.results_path.read_text(encoding="utf-8")
    assert "never-write-this" not in contents
    assert "[REDACTED]" in contents


def test_atomic_json_write_produces_valid_file(tmp_path) -> None:
    store = ArtifactStore(tmp_path, "run-1")

    store.write_json("metrics.json", {"value": 0.75})

    assert json.loads((store.run_dir / "metrics.json").read_text(encoding="utf-8")) == {"value": 0.75}
    assert not (store.run_dir / "metrics.json.tmp").exists()


def test_markdown_report_contains_uniform_comparison_columns_and_failed_track() -> None:
    comparison = MetricComparison.from_values(
        metric="root_cause_accuracy",
        direction=MetricDirection.HIGHER_IS_BETTER,
        baseline_name="checklist_v2",
        baseline_value=0.5,
        current_name="current_full_agent",
        current_value=0.7,
        ci95_low=0.1,
        ci95_high=0.3,
        sample_size=60,
        units="proportion",
    )

    report = render_markdown_report(
        run_id="run-1",
        comparisons_by_track={"orchestrator": [comparison], "alignment": []},
        track_statuses={"orchestrator": "passed", "alignment": "error: missing checkpoint"},
        limitations=["Synthetic data does not prove production accuracy."],
    )

    assert "| Metric | Baseline | Current | Absolute delta | Relative delta | 95% CI | N | Verdict |" in report
    assert "checklist_v2: 0.5000" in report
    assert "current_full_agent: 0.7000" in report
    assert "+0.2000" in report
    assert "alignment" in report
    assert "missing checkpoint" in report
    assert "Synthetic data" in report
