from benchmarks.forensics.tracks.runbook_rag import BenchmarkDenseEncoder, run_runbook_rag_track


def test_runbook_track_uses_production_hybrid_index() -> None:
    result = run_runbook_rag_track()

    assert result.status == "passed"
    assert result.details["production_components"] == ["RunbookIndexBuilder", "QdrantRunbookIndex"]


def test_runbook_rag_track_accepts_injected_encoder_and_alias() -> None:
    result = run_runbook_rag_track(encoder=BenchmarkDenseEncoder(), alias="injected_benchmark_runbooks")

    assert result.status == "passed"
    assert result.details["encoder"] == "benchmark/deterministic-domain-encoder"
    by_metric = {item.metric: item for item in result.comparisons}
    assert by_metric["recall_at_1"].current_value > by_metric["recall_at_1"].baseline_value
    assert by_metric["recall_at_3"].current_value >= by_metric["recall_at_1"].current_value
    assert by_metric["recall_at_5"].current_value >= by_metric["recall_at_3"].current_value
    assert by_metric["mean_reciprocal_rank_at_10"].current_value > 0.0
    assert by_metric["correct_version_at_1_rate"].current_value == by_metric["recall_at_1"].current_value
    assert by_metric["boundary_context_completeness_at_1"].current_value > by_metric["boundary_context_completeness_at_1"].baseline_value
    assert by_metric["duplicate_document_rate_at_5"].current_value < by_metric["duplicate_document_rate_at_5"].baseline_value
    assert result.details["documents"] == 60
    assert result.details["cases"] == 1_500
    assert result.details["chunks"] >= 150
    assert result.details["overlap_chunks"] >= 3
    assert result.details["boundary_cases"] == 60
