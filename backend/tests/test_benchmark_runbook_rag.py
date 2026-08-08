from benchmarks.experimentops.tracks.runbook_rag import BenchmarkDenseEncoder, run_runbook_rag_track


def test_runbook_track_uses_production_hybrid_index() -> None:
    result = run_runbook_rag_track()

    assert result.status == "passed"
    assert result.details["production_components"] == ["RunbookIndexBuilder", "QdrantRunbookIndex"]


def test_runbook_rag_track_accepts_injected_encoder_and_alias() -> None:
    result = run_runbook_rag_track(encoder=BenchmarkDenseEncoder(), alias="injected_benchmark_runbooks")

    assert result.status == "passed"
    assert result.details["encoder"] == "benchmark/deterministic-domain-encoder"
    by_metric = {item.metric: item for item in result.comparisons}
    assert by_metric["recall_at_1"].current_value == 1.0
    assert by_metric["correct_version_rate"].current_value == 1.0
