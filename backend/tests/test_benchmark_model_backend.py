from benchmarks.experimentops.tracks.model_backend import run_model_backend_track


def test_model_backend_track_measures_repair_and_retry_reliability() -> None:
    result = run_model_backend_track()

    assert result.status == "passed"
    by_metric = {item.metric: item for item in result.comparisons}
    assert by_metric["valid_response_rate"].current_value > by_metric["valid_response_rate"].baseline_value
    assert by_metric["silent_fallback_count"].current_value == 0.0
    assert result.details["production_components"] == ["OpenAICompatibleBackend"]
