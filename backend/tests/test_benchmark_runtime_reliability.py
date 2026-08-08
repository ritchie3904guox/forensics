from benchmarks.experimentops.tracks.runtime_reliability import run_runtime_reliability_track


def test_runtime_track_measures_idempotency_and_sse_resume(tmp_path) -> None:
    result = run_runtime_reliability_track(database_path=tmp_path / "runtime-benchmark.db")
    by_metric = {item.metric: item for item in result.comparisons}

    assert result.status == "passed"
    assert by_metric["duplicate_side_effect_count"].current_value == 0.0
    assert by_metric["sse_resume_completeness"].current_value == 1.0
    assert result.details["production_components"] == ["ExperimentStore", "RedisInvestigationEventStream"]
