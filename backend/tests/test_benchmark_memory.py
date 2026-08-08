from benchmarks.experimentops.tracks.memory import run_memory_track


def test_memory_track_uses_lifecycle_index_and_filters_contamination() -> None:
    result = run_memory_track(case_count=12)

    assert result.status == "passed"
    by_metric = {item.metric: item for item in result.comparisons}
    assert by_metric["useful_memory_precision"].current_value > by_metric["useful_memory_precision"].baseline_value
    assert by_metric["expired_or_superseded_recall_rate"].current_value == 0.0
    assert result.details["production_components"] == ["IncidentMemoryIndex"]
