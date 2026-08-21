import pytest

from benchmarks.forensics.tracks.runbook_rag import (
    BenchmarkDenseEncoder,
    _graded_ndcg_at_k,
    _queries,
    run_runbook_rag_track,
)


def test_runbook_track_uses_production_hybrid_index() -> None:
    result = run_runbook_rag_track()

    assert result.status == "passed"
    assert result.details["production_components"] == ["RunbookIndexBuilder", "QdrantRunbookIndex"]


def test_runbook_rag_track_accepts_injected_encoder_and_alias() -> None:
    result = run_runbook_rag_track(encoder=BenchmarkDenseEncoder(), alias="injected_benchmark_runbooks")

    assert result.status == "passed"
    assert result.details["encoder"] == "benchmark/deterministic-domain-encoder"
    by_metric = {item.metric: item for item in result.comparisons}
    assert by_metric["hit_at_3"].current_value >= by_metric["hit_at_1"].current_value
    assert by_metric["hit_at_5"].current_value >= by_metric["hit_at_3"].current_value
    assert by_metric["recall_at_5"].current_value > 0.0
    assert by_metric["mean_reciprocal_rank_at_5"].current_value > 0.0
    assert by_metric["graded_ndcg_at_5"].current_value > 0.0
    assert by_metric["no_answer_false_positive_rate_at_5"].current_value == 1.0
    assert 0.0 <= by_metric["boundary_context_completeness_at_1"].current_value <= 1.0
    assert by_metric["retrieval_latency_p50_ms"].current_value > 0.0
    assert by_metric["retrieval_latency_p95_ms"].current_value >= by_metric["retrieval_latency_p50_ms"].current_value
    assert result.details["documents"] == 60
    assert result.details["cases"] == 125
    assert result.details["answerable_queries"] == 110
    assert result.details["single_relevance_queries"] == 100
    assert result.details["multi_relevance_queries"] == 10
    assert result.details["no_answer_queries"] == 15
    assert result.details["independent_answer_clusters"] == 15
    assert result.details["independent_no_answer_clusters"] == 3
    assert result.details["production_top_k"] == 5
    assert result.details["chunks"] >= 150
    assert result.details["overlap_chunks"] >= 3
    assert result.details["boundary_cases"] == 3
    assert result.details["baseline"].endswith("without rerank")
    assert result.details["current"].endswith("configured reranker")
    assert result.details["naive_rag_baseline"]["chunks"] > 0
    assert result.details["naive_rag_baseline"]["implementation"].startswith("independent Qdrant")
    assert "naive_rag_macro" in result.details["reference_baselines"]
    assert "legacy_hybrid_macro" in result.details["reference_baselines"]


def test_runbook_query_set_has_graded_and_no_answer_cases() -> None:
    queries = _queries()

    assert len({query.id for query in queries}) == len(queries)
    assert all(1 <= grade <= 3 for query in queries for grade in query.relevance.values())
    assert sum(len(query.relevance) > 1 for query in queries) == 10
    assert sum(not query.expects_answer for query in queries) == 15


def test_graded_ndcg_rewards_primary_before_secondary() -> None:
    relevance = {"primary": 3, "secondary": 2}

    assert _graded_ndcg_at_k(["primary", "secondary"], relevance, 5) == pytest.approx(1.0)
    assert _graded_ndcg_at_k(["secondary", "primary"], relevance, 5) < 1.0
    assert _graded_ndcg_at_k(["unrelated"], relevance, 5) == 0.0
    assert _graded_ndcg_at_k(["primary", "primary"], relevance, 5) < 1.0
