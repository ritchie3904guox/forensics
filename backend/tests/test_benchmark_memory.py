from benchmarks.forensics.tracks.memory import run_memory_track


def test_memory_track_uses_strong_lifecycle_baseline_and_filters_contamination() -> None:
    result = run_memory_track(case_count=167)

    assert result.status == "passed"
    by_metric = {item.metric: item for item in result.comparisons}
    assert by_metric["trusted_memory_hit_rate_at_2"].current_value >= 0.0
    assert (
        by_metric["trusted_memory_ndcg_at_5"].current_value
        > by_metric["trusted_memory_ndcg_at_5"].baseline_value
    )
    assert (
        by_metric["trusted_memory_recall_at_2"].current_value
        > by_metric["trusted_memory_recall_at_2"].baseline_value
    )
    assert by_metric["unverified_decision_leak_rate"].current_value == 0.0
    assert by_metric["conflicted_memory_leak_rate"].current_value == 0.0
    assert (
        by_metric["stable_promotion_precision"].current_value
        > by_metric["stable_promotion_precision"].baseline_value
    )
    assert result.details["production_components"] == [
        "IncidentMemoryIndex",
        "PersistentIncidentMemoryRepository",
        "MemoryLifecycle",
    ]
    assert result.details["retrieval_queries"] == 167
    assert [group["queries"] for group in result.details["query_groups"]] == [
        29,
        31,
        33,
        35,
        39,
    ]
    assert result.details["promotion_episodes"] == 113
    density_slices = {
        item["density"]: item["queries"]
        for item in result.details["memory_density_slices"]
    }
    assert density_slices == {"high": 58, "medium": 68, "low": 41}
