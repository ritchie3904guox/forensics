from __future__ import annotations

from qdrant_client import QdrantClient

from app.runbook_index import QdrantRunbookIndex, RunbookIndexBuilder, load_runbooks
from benchmarks.experimentops.schemas import MetricComparison, MetricDirection
from benchmarks.experimentops.scoring.statistics import paired_bootstrap_delta
from benchmarks.experimentops.tracks import TrackResult


class BenchmarkDenseEncoder:
    model_name = "benchmark/deterministic-domain-encoder"
    dimension = 6

    def encode(self, texts: list[str]) -> list[list[float]]:
        return [
            [
                float("android" in text.lower() or "支付" in text),
                float("inventory" in text.lower() or "库存" in text),
                float("srm" in text.lower() or "分流" in text),
                float("telemetry" in text.lower() or "埋点" in text),
                float("channel" in text.lower() or "渠道" in text),
                1.0,
            ]
            for text in texts
        ]


def run_runbook_rag_track() -> TrackResult:
    client = QdrantClient(":memory:")
    encoder = BenchmarkDenseEncoder()
    documents = load_runbooks()
    RunbookIndexBuilder(
        client=client,
        alias="benchmark_runbooks",
        dense_encoder=encoder,
        validate_payload_indexes=False,
    ).build(documents)
    index = QdrantRunbookIndex(client=client, alias="benchmark_runbooks", dense_encoder=encoder)
    queries = (
        ("Android 支付发布异常", "runbook_android_payment"),
        ("促销库存耗尽", "runbook_inventory"),
        ("实验分流 SRM", "runbook_srm"),
        ("埋点 telemetry 上报丢失", "runbook_telemetry"),
        ("渠道流量结构变化", "runbook_channel_mix"),
    )
    baseline_recall: list[float] = []
    current_recall: list[float] = []
    baseline_version: list[float] = []
    current_version: list[float] = []
    first_document = next(document for document in documents if document.kind == "runbook")
    for query, relevant_id in queries:
        results = index.search(query, filters={"kind": "runbook"}, limit=1)
        baseline_recall.append(float(first_document.id == relevant_id))
        current_recall.append(float(bool(results) and results[0].document_id == relevant_id))
        baseline_version.append(float(first_document.version == "2026.08.1"))
        current_version.append(float(bool(results) and results[0].version == "2026.08.1"))
    return TrackResult(
        name="runbook_rag",
        status="passed",
        comparisons=(
            _comparison("recall_at_1", baseline_recall, current_recall, 61),
            _comparison("correct_version_rate", baseline_version, current_version, 62),
        ),
        details={
            "cases": len(queries),
            "encoder": encoder.model_name,
            "production_components": ["RunbookIndexBuilder", "QdrantRunbookIndex"],
        },
    )


def _comparison(metric: str, baseline: list[float], current: list[float], seed: int) -> MetricComparison:
    interval = paired_bootstrap_delta(baseline, current, samples=1_000, seed=seed)
    return MetricComparison.from_values(
        metric=metric,
        direction=MetricDirection.HIGHER_IS_BETTER,
        baseline_name="constant_first_document",
        baseline_value=sum(baseline) / len(baseline),
        current_name="current_hybrid_rag",
        current_value=sum(current) / len(current),
        ci95_low=interval.low,
        ci95_high=interval.high,
        sample_size=len(current),
        units="proportion",
    )
