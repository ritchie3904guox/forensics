from __future__ import annotations

from dataclasses import dataclass
from math import log2
from pathlib import Path
import re
from time import perf_counter
from typing import Any
from uuid import NAMESPACE_URL, uuid5

from qdrant_client import QdrantClient, models
from rank_bm25 import BM25Okapi

from app.runbook_index import (
    DENSE_VECTOR_NAME,
    SPARSE_VECTOR_NAME,
    QdrantRunbookIndex,
    RunbookChunk,
    RunbookDocument,
    RunbookIndexBuilder,
    BM25_TOKENIZER_LEGACY,
    chunk_runbooks,
    load_runbooks,
    _bm25_tokens,
)
from benchmarks.forensics.schemas import MetricComparison, MetricDirection
from benchmarks.forensics.scoring.statistics import paired_cluster_bootstrap_delta
from benchmarks.forensics.tracks import TrackResult


class BenchmarkDenseEncoder:
    """Deterministic fake encoder used to exercise the production Qdrant/BM25 pipeline."""

    model_name = "benchmark/deterministic-domain-encoder"
    token_groups = (
        ("android", "安卓", "checkout", "mobile release"),
        ("inventory", "stock", "库存耗尽", "sold out", "units unavailable", "depletion"),
        ("srm", "sample ratio", "fifty fifty", "cohort sizes", "分流比例", "样本比例"),
        ("telemetry loss", "tracking events", "instrumentation", "上报丢失", "数据不完整"),
        ("channel mix", "traffic source", "organic share", "渠道流量", "渠道占比", "acquisition mix"),
        ("ios", "apple pay", "iphone", "苹果手机", "universal link", "payment callback"),
        ("gateway", "upstream timeout", "网关", "接口 p95", "provider latency"),
        ("coupon", "voucher", "优惠券", "qualification check"),
        ("lock contention", "oversell", "预占", "锁冲突", "duplicate reservation"),
        ("bot", "crawler", "non-human", "机器人", "爬虫"),
        ("duplicate telemetry", "duplicate event", "dedup", "重复上报", "重复事件", "message replay"),
        ("attribution", "归因", "回传延迟", "classified as direct"),
        ("metric definition", "definition drift", "指标定义", "口径不一致", "denominator"),
        ("guardrail", "refund", "complaint", "crash", "护栏", "退款率", "投诉率"),
        ("feature flag", "exposure record", "experiment bucket", "stale cdn", "flag assignment", "曝光日志", "配置不一致"),
    )
    dimension = len(token_groups) + 1

    def encode(self, texts: list[str]) -> list[list[float]]:
        return [
            [
                *(float(any(token in text.lower() for token in group)) for group in self.token_groups),
                1.0,
            ]
            for text in texts
        ]


class BenchmarkCrossEncoderReranker:
    """Deterministic protocol double for the production cross-encoder boundary."""

    def __init__(self, encoder: BenchmarkDenseEncoder):
        self.encoder = encoder

    def __call__(self, query: str, passages: list[str]) -> list[float]:
        query_vector = self.encoder.encode([query])[0]
        query_norm = sum(value * value for value in query_vector) ** 0.5
        lexical_scores = BM25Okapi([_bm25_tokens(passage) for passage in passages]).get_scores(
            _bm25_tokens(query)
        )
        scores = []
        for passage_vector, lexical in zip(
            self.encoder.encode(passages),
            lexical_scores,
            strict=True,
        ):
            passage_norm = sum(value * value for value in passage_vector) ** 0.5
            semantic = (
                sum(left * right for left, right in zip(query_vector, passage_vector, strict=True))
                / (query_norm * passage_norm)
                if query_norm and passage_norm
                else 0.0
            )
            scores.append(float(semantic + 0.1 * lexical))
        return scores


class LiveBgeM3Encoder:
    def __init__(self, *, model_name: str, dimension: int, model_dir: Path, device: str):
        self.model_name = model_name
        self.dimension = dimension
        self.model_dir = model_dir
        self.device = device
        self._embedder: Any | None = None

    def encode(self, texts: list[str]) -> list[list[float]]:
        if self._embedder is None:
            from app.vector_store import BgeM3Embedder

            self._embedder = BgeM3Embedder(
                model_name=self.model_name,
                model_dir=self.model_dir,
                device=self.device,
            )
        return self._embedder.encode(texts)


class LiveBgeReranker:
    def __init__(
        self,
        *,
        model_name: str,
        model_dir: Path,
        device: str,
        batch_size: int = 2,
        max_length: int = 1024,
    ) -> None:
        self.model_name = model_name
        self.model_dir = model_dir
        self.device = device
        self.batch_size = batch_size
        self.max_length = max_length
        self._reranker: Any | None = None

    def __call__(self, query: str, passages: list[str]) -> list[float]:
        if self._reranker is None:
            from app.vector_store import BgeReranker

            self._reranker = BgeReranker(
                model_name=self.model_name,
                model_dir=self.model_dir,
                device=self.device,
                batch_size=self.batch_size,
                max_length=self.max_length,
            )
        return self._reranker.score(query, passages)


_DEFAULT_RERANKER = object()
PRODUCTION_TOP_K = 5


@dataclass(frozen=True)
class RetrievalQuery:
    id: str
    text: str
    relevance: dict[str, int]
    category: str
    required_context: tuple[str, ...] = ()

    @property
    def expects_answer(self) -> bool:
        return bool(self.relevance)


@dataclass(frozen=True)
class NaiveDenseResult:
    document_id: str
    content: str
    score: float


class NaiveDenseQdrantBaseline:
    """Independent fixed-window, single-vector cosine retrieval baseline."""

    def __init__(self, *, client: Any, collection_name: str, dense_encoder: Any) -> None:
        self.client = client
        self.collection_name = collection_name
        self.dense_encoder = dense_encoder

    def build(self, documents: list[RunbookDocument]) -> None:
        if self.client.collection_exists(self.collection_name):
            self.client.delete_collection(self.collection_name)
        self.client.create_collection(
            collection_name=self.collection_name,
            vectors_config=models.VectorParams(
                size=self.dense_encoder.dimension,
                distance=models.Distance.COSINE,
            ),
        )
        chunks = _naive_fixed_window_chunks(documents)
        vectors = self.dense_encoder.encode([content for _, _, content in chunks])
        points = [
            models.PointStruct(
                id=str(uuid5(NAMESPACE_URL, chunk_id)),
                vector=vector,
                payload={"document_id": document_id, "content": content, "kind": "runbook"},
            )
            for (chunk_id, document_id, content), vector in zip(chunks, vectors, strict=True)
        ]
        self.client.upsert(
            collection_name=self.collection_name,
            points=points,
            wait=True,
        )

    def search(self, query: str, *, limit: int = PRODUCTION_TOP_K) -> list[NaiveDenseResult]:
        vector = self.dense_encoder.encode([query])[0]
        response = self.client.query_points(
            collection_name=self.collection_name,
            query=vector,
            query_filter=models.Filter(
                must=[
                    models.FieldCondition(
                        key="kind",
                        match=models.MatchValue(value="runbook"),
                    )
                ]
            ),
            limit=limit,
            with_payload=True,
        )
        return [
            NaiveDenseResult(
                document_id=str(dict(point.payload or {}).get("document_id", "")),
                content=str(dict(point.payload or {}).get("content", "")),
                score=float(point.score),
            )
            for point in response.points
        ]


def run_runbook_rag_track(
    *,
    client: QdrantClient | None = None,
    encoder: Any | None = None,
    reranker: Any = _DEFAULT_RERANKER,
    alias: str = "benchmark_runbooks",
    validate_payload_indexes: bool = False,
    rerank_top_k: int = 3,
    rerank_min_margin: float = 0.0,
) -> TrackResult:
    client = client or QdrantClient(":memory:")
    encoder = encoder or BenchmarkDenseEncoder()
    resolved_reranker = (
        BenchmarkCrossEncoderReranker(encoder)
        if reranker is _DEFAULT_RERANKER
        else reranker
    )
    documents = [*load_runbooks(), *_distractor_documents(44)]
    baseline_alias = f"{alias}_baseline"
    RunbookIndexBuilder(
        client=client,
        alias=baseline_alias,
        dense_encoder=encoder,
        validate_payload_indexes=validate_payload_indexes,
        sparse_tokenizer_name=BM25_TOKENIZER_LEGACY,
    ).build(documents)
    RunbookIndexBuilder(
        client=client,
        alias=alias,
        dense_encoder=encoder,
        validate_payload_indexes=validate_payload_indexes,
    ).build(documents)
    legacy_index = QdrantRunbookIndex(
        client=client,
        alias=baseline_alias,
        dense_encoder=encoder,
        document_level_fusion=False,
        expand_query_terms=False,
        standard_bm25_query=False,
    )
    baseline_index = QdrantRunbookIndex(
        client=client,
        alias=alias,
        dense_encoder=encoder,
        document_level_fusion=True,
        expand_query_terms=False,
    )
    current_index = QdrantRunbookIndex(
        client=client,
        alias=alias,
        dense_encoder=encoder,
        reranker=resolved_reranker,
        document_level_fusion=True,
        expand_query_terms=False,
        rerank_top_k=rerank_top_k,
        rerank_min_margin=rerank_min_margin,
        reranker_fail_open=False,
    )
    bm25_only_index = QdrantRunbookIndex(
        client=client,
        alias=alias,
        dense_encoder=encoder,
        document_level_fusion=False,
        retrieval_channels=frozenset({SPARSE_VECTOR_NAME}),
    )
    dense_only_index = QdrantRunbookIndex(
        client=client,
        alias=alias,
        dense_encoder=encoder,
        document_level_fusion=False,
        retrieval_channels=frozenset({DENSE_VECTOR_NAME}),
    )
    naive_index = NaiveDenseQdrantBaseline(
        client=client,
        collection_name=f"{alias}_naive_dense",
        dense_encoder=encoder,
    )
    naive_index.build(documents)
    queries = _queries()

    answer_metric_keys = ("h1", "h3", "h5", "recall", "mrr", "ndcg", "boundary")
    baseline_scores = {metric: [] for metric in answer_metric_keys}
    current_scores = {metric: [] for metric in answer_metric_keys}
    legacy_scores = {metric: [] for metric in answer_metric_keys}
    bm25_only_scores = {metric: [] for metric in answer_metric_keys}
    dense_only_scores = {metric: [] for metric in answer_metric_keys}
    naive_scores = {metric: [] for metric in answer_metric_keys}
    no_answer_scores = {
        "baseline": [],
        "current": [],
        "legacy": [],
        "bm25_only": [],
        "dense_only": [],
        "naive_rag": [],
    }
    naive_latencies: list[float] = []
    baseline_latencies: list[float] = []
    current_latencies: list[float] = []
    answer_clusters: list[str] = []
    no_answer_clusters: list[str] = []
    case_rows: list[dict[str, object]] = []
    for warmup_case in queries[:3]:
        naive_index.search(warmup_case.text, limit=PRODUCTION_TOP_K)
        baseline_index.search(warmup_case.text, filters={"kind": "runbook"}, limit=PRODUCTION_TOP_K)
        current_index.search(warmup_case.text, filters={"kind": "runbook"}, limit=PRODUCTION_TOP_K)

    def timed_search(index: QdrantRunbookIndex, query: str) -> tuple[list[Any], float]:
        started = perf_counter()
        results = index.search(query, filters={"kind": "runbook"}, limit=PRODUCTION_TOP_K)
        return results, (perf_counter() - started) * 1_000.0

    def timed_naive_search(query: str) -> tuple[list[Any], float]:
        started = perf_counter()
        results = naive_index.search(query, limit=PRODUCTION_TOP_K)
        return results, (perf_counter() - started) * 1_000.0

    for query_index, query_case in enumerate(queries):
        query = query_case.text
        timings: dict[str, list[float]] = {"naive_rag": [], "baseline": [], "current": []}
        timed_results: dict[str, list[Any]] = {"naive_rag": [], "baseline": [], "current": []}
        timed_systems = {
            "naive_rag": timed_naive_search,
            "baseline": lambda text: timed_search(baseline_index, text),
            "current": lambda text: timed_search(current_index, text),
        }
        system_order = ("naive_rag", "baseline", "current")
        for repeat in range(3):
            offset = (query_index + repeat) % len(system_order)
            ordered_names = (*system_order[offset:], *system_order[:offset])
            for system_name in ordered_names:
                results, elapsed = timed_systems[system_name](query)
                timed_results[system_name] = results
                timings[system_name].append(elapsed)
        naive_results = timed_results["naive_rag"]
        baseline_results = timed_results["baseline"]
        current_results = timed_results["current"]
        naive_latencies.append(sorted(timings["naive_rag"])[1])
        baseline_latencies.append(sorted(timings["baseline"])[1])
        current_latencies.append(sorted(timings["current"])[1])
        bm25_only_results = bm25_only_index.search(
            query,
            filters={"kind": "runbook"},
            limit=PRODUCTION_TOP_K,
        )
        dense_only_results = dense_only_index.search(
            query,
            filters={"kind": "runbook"},
            limit=PRODUCTION_TOP_K,
        )
        legacy_results = legacy_index.search(
            query,
            filters={"kind": "runbook"},
            limit=PRODUCTION_TOP_K,
        )
        baseline_ranking = [result.document_id for result in baseline_results]
        current_ranking = [result.document_id for result in current_results]
        result_sets = {
            "naive_rag": (naive_scores, naive_results),
            "baseline": (baseline_scores, baseline_results),
            "current": (current_scores, current_results),
            "legacy": (legacy_scores, legacy_results),
            "bm25_only": (bm25_only_scores, bm25_only_results),
            "dense_only": (dense_only_scores, dense_only_results),
        }
        if query_case.expects_answer:
            for system_name, (scores, results) in result_sets.items():
                _record_retrieval_scores(
                    scores,
                    [result.document_id for result in results],
                    results,
                    query_case.relevance,
                    query_case.required_context if system_name in {"baseline", "current"} else (),
                )
            answer_clusters.append(query_case.category)
        else:
            for system_name, (_, results) in result_sets.items():
                no_answer_scores[system_name].append(float(bool(results[:PRODUCTION_TOP_K])))
            no_answer_clusters.append(query_case.category)
        case_rows.append(
            {
                "query_id": query_case.id,
                "category": query_case.category,
                "query": query,
                "expects_answer": query_case.expects_answer,
                "graded_relevance": dict(query_case.relevance),
                "required_context_terms": list(query_case.required_context),
                "naive_top_5": [result.document_id for result in naive_results[:5]],
                "baseline_top_5": baseline_ranking[:5],
                "current_top_5": current_ranking[:5],
                "rerank_changed_top_1": bool(
                    baseline_ranking and current_ranking and baseline_ranking[0] != current_ranking[0]
                ),
            }
        )

    comparisons = (
        _comparison("hit_at_1", baseline_scores["h1"], current_scores["h1"], answer_clusters, 61),
        _comparison("hit_at_3", baseline_scores["h3"], current_scores["h3"], answer_clusters, 62),
        _comparison("hit_at_5", baseline_scores["h5"], current_scores["h5"], answer_clusters, 63),
        _comparison("recall_at_5", baseline_scores["recall"], current_scores["recall"], answer_clusters, 64),
        _comparison("mean_reciprocal_rank_at_5", baseline_scores["mrr"], current_scores["mrr"], answer_clusters, 65),
        _comparison("graded_ndcg_at_5", baseline_scores["ndcg"], current_scores["ndcg"], answer_clusters, 66),
        _comparison(
            "boundary_context_completeness_at_1",
            baseline_scores["boundary"],
            current_scores["boundary"],
            [query.category for query in queries if query.required_context],
            67,
        ),
        _comparison(
            "no_answer_false_positive_rate_at_5",
            no_answer_scores["baseline"],
            no_answer_scores["current"],
            no_answer_clusters,
            68,
            direction=MetricDirection.LOWER_IS_BETTER,
        ),
        _point_comparison(
            "retrieval_latency_p50_ms",
            _percentile(baseline_latencies, 50),
            _percentile(current_latencies, 50),
            len(queries),
            units="milliseconds",
        ),
        _point_comparison(
            "retrieval_latency_p95_ms",
            _percentile(baseline_latencies, 95),
            _percentile(current_latencies, 95),
            len(queries),
            units="milliseconds",
        ),
    )
    current_chunks = chunk_runbooks(documents)
    naive_chunks = _naive_fixed_window_chunks(documents)
    return TrackResult(
        name="runbook_rag",
        status="passed",
        comparisons=comparisons,
        details={
            "cases": len(queries),
            "documents": len(documents),
            "runbooks": sum(document.kind == "runbook" for document in documents),
            "chunks": len(current_chunks),
            "overlap_chunks": sum(bool(chunk.overlap_characters) for chunk in current_chunks),
            "average_chunk_characters": sum(len(chunk.content) for chunk in current_chunks) / len(current_chunks),
            "maximum_chunk_characters": max(len(chunk.content) for chunk in current_chunks),
            "answerable_queries": sum(query.expects_answer for query in queries),
            "single_relevance_queries": sum(len(query.relevance) == 1 for query in queries),
            "multi_relevance_queries": sum(len(query.relevance) > 1 for query in queries),
            "no_answer_queries": sum(not query.expects_answer for query in queries),
            "independent_answer_clusters": len(set(answer_clusters)),
            "independent_no_answer_clusters": len(set(no_answer_clusters)),
            "production_top_k": PRODUCTION_TOP_K,
            "query_level_hits": {
                "naive_rag": {
                    "at_1": int(sum(naive_scores["h1"])),
                    "at_3": int(sum(naive_scores["h3"])),
                    "at_5": int(sum(naive_scores["h5"])),
                },
                "baseline": {
                    "at_1": int(sum(baseline_scores["h1"])),
                    "at_3": int(sum(baseline_scores["h3"])),
                    "at_5": int(sum(baseline_scores["h5"])),
                },
                "current": {
                    "at_1": int(sum(current_scores["h1"])),
                    "at_3": int(sum(current_scores["h3"])),
                    "at_5": int(sum(current_scores["h5"])),
                },
            },
            "reference_baselines": {
                "naive_rag_macro": _score_summary(naive_scores, answer_clusters, no_answer_scores["naive_rag"]),
                "legacy_hybrid_macro": _score_summary(legacy_scores, answer_clusters, no_answer_scores["legacy"]),
                "bm25_only_macro": _score_summary(bm25_only_scores, answer_clusters, no_answer_scores["bm25_only"]),
                "dense_only_macro": _score_summary(dense_only_scores, answer_clusters, no_answer_scores["dense_only"]),
                "hybrid_no_rerank_macro": _score_summary(baseline_scores, answer_clusters, no_answer_scores["baseline"]),
                "hybrid_with_rerank_macro": _score_summary(current_scores, answer_clusters, no_answer_scores["current"]),
            },
            "latency_ms": {
                "naive_rag": {
                    "p50": _percentile(naive_latencies, 50),
                    "p95": _percentile(naive_latencies, 95),
                },
                "hybrid_no_rerank": {
                    "p50": _percentile(baseline_latencies, 50),
                    "p95": _percentile(baseline_latencies, 95),
                },
                "hybrid_with_rerank": {
                    "p50": _percentile(current_latencies, 50),
                    "p95": _percentile(current_latencies, 95),
                },
            },
            "boundary_cases": sum(bool(query.required_context) for query in queries),
            "query_categories": sorted({query.category for query in queries}),
            "encoder": encoder.model_name,
            "reranker": getattr(resolved_reranker, "model_name", type(resolved_reranker).__name__),
            "rerank_top_k": rerank_top_k,
            "rerank_min_margin": rerank_min_margin,
            "rerank_changed_top_1_queries": sum(
                bool(row["rerank_changed_top_1"]) for row in case_rows
            ),
            "client_mode": "in_memory_or_injected_fake_by_default",
            "case_results": case_rows,
            "naive_rag_baseline": {
                "implementation": "independent Qdrant cosine retrieval; does not call QdrantRunbookIndex",
                "chunking": "fixed 600-character windows with 90-character overlap",
                "embedding": "BGE-M3 body chunk single vector",
                "retrieval": "cosine Top-5 chunks without BM25, title vectors, RRF, document aggregation, rerank, or neighbor expansion",
                "chunks": len(naive_chunks),
            },
            "baseline": "TF-preserving identifier index + binary BM25 query weights + document-level RRF, without rerank",
            "current": "the same index and retrieval candidates + configured reranker",
            "confidence_interval": "paired macro-cluster bootstrap by incident category",
            "evaluation_protocol": "production Top-5; binary Recall/MRR and graded nDCG on answerable queries; forced-return false-positive rate on no-answer queries",
            "latency_protocol": "three warm runs, alternating execution order, per-query median of three timings, then P50/P95 across queries",
            "production_components": ["RunbookIndexBuilder", "QdrantRunbookIndex"],
        },
    )


def _legacy_chunk_runbooks(
    documents: list[RunbookDocument] | tuple[RunbookDocument, ...],
    *,
    max_characters: int = 480,
) -> list[RunbookChunk]:
    chunks: list[RunbookChunk] = []
    for document in documents:
        paragraphs = [part.strip() for part in re.split(r"\n\s*\n", document.content) if part.strip()]
        parts = [
            paragraph[offset : offset + max_characters]
            for paragraph in paragraphs
            for offset in range(0, len(paragraph), max_characters)
        ]
        chunks.extend(
            RunbookChunk(
                id=f"{document.id}#chunk-{position}",
                document_id=document.id,
                title=document.title,
                kind=document.kind,
                version=document.version,
                source=document.source,
                source_path=document.source_path,
                tags=document.tags,
                position=position,
                content=content,
            )
            for position, content in enumerate(parts, start=1)
        )
    return chunks


def _naive_fixed_window_chunks(
    documents: list[RunbookDocument],
    *,
    window_characters: int = 600,
    overlap_characters: int = 90,
) -> list[tuple[str, str, str]]:
    if overlap_characters >= window_characters:
        raise ValueError("Naive RAG overlap must be smaller than the chunk window")
    step = window_characters - overlap_characters
    chunks: list[tuple[str, str, str]] = []
    for document in documents:
        if document.kind != "runbook":
            continue
        content = document.content.strip()
        for position, offset in enumerate(range(0, len(content), step), start=1):
            chunk = content[offset : offset + window_characters].strip()
            if chunk:
                chunks.append(
                    (
                        f"naive:{document.id}:{position}",
                        document.id,
                        chunk,
                    )
                )
    return chunks


QUERY_VARIANT_TEMPLATES = (
    "{query}",
    "How should operators diagnose: {query}",
    "Production symptom: {query}",
    "Alert summary: {query}",
    "Need the correct runbook for {query}",
    "Unexpected behavior: {query}",
    "Which diagnostic guide covers {query}",
    "Find operational evidence for {query}",
    "Troubleshooting request: {query}",
    "No clear root cause yet; {query}",
    "请排查：{query}",
    "线上告警：{query}",
    "故障现象是 {query}，应该检查什么",
    "值班人员需要处理：{query}",
    "排除常规波动后仍出现：{query}",
    "请提供对应 Runbook：{query}",
    "现象描述：{query}；需要判断条件和停止规则",
    "调查请求：{query}；请给出证据检查顺序",
    "用户反馈与监控同时显示：{query}",
    "在实验流量中观察到 {query}，需要定位原因",
)


def _queries() -> tuple[RetrievalQuery, ...]:
    families = {
        "runbook_android_payment": (
            "android_payment",
            (
                "Android payment release regression",
                "checkout conversion dropped after Android rollout",
                "安卓支付发布后转化下降",
                "android checkout failure investigation",
                "payment conversion regression on android app",
                "new mobile release broke checkout payments",
                "android payment incident runbook",
                "how to diagnose checkout loss after app release",
                "Android 支付转化异常怎么排查",
                "payment failures limited to android",
            ),
        ),
        "runbook_inventory": (
            "inventory",
            (
                "promotional inventory depleted",
                "stock exhausted during experiment",
                "促销库存耗尽排查",
                "variant has no available units",
                "inventory depletion conversion incident",
                "stockout caused purchase decline",
                "库存为零以后转化下降",
                "inventory runbook for sold out campaign",
                "promotion units unavailable",
                "diagnose experiment stock exhaustion",
            ),
        ),
        "runbook_srm": (
            "allocation",
            (
                "experiment allocation SRM",
                "sample ratio mismatch investigation",
                "实验分流比例异常",
                "control treatment allocation imbalance",
                "srm diagnostic procedure",
                "traffic split is not fifty fifty",
                "分流样本比例不一致",
                "allocation ratio drift",
                "unexpected experiment cohort sizes",
                "how to debug sample ratio mismatch",
            ),
        ),
        "runbook_telemetry": (
            "telemetry",
            (
                "telemetry delivery loss",
                "tracking events stopped reporting",
                "埋点上报丢失排查",
                "conversion metric missing instrumentation",
                "event delivery rate dropped",
                "telemetry quality incident runbook",
                "tracking pipeline caused apparent conversion loss",
                "埋点数据不完整",
                "missing payment events in telemetry",
                "diagnose instrumentation reporting failure",
            ),
        ),
        "runbook_channel_mix": (
            "channel_mix",
            (
                "acquisition channel mix shift",
                "traffic moved to lower converting channel",
                "渠道流量结构变化",
                "paid organic share changed",
                "channel composition conversion incident",
                "diagnose acquisition mix drift",
                "低转化渠道占比升高",
                "marketing channel distribution changed",
                "channel mix runbook",
                "conversion changed after traffic source shift",
            ),
        ),
        "runbook_ios_payment": (
            "ios_payment",
            (
                "iOS release caused Apple Pay checkout failures",
                "苹果手机更新后付款授权成功但订单没更新",
                "ios payment callback regression",
                "new iPhone app cannot open checkout",
                "Universal Link and payment callback investigation",
            ),
        ),
        "runbook_payment_gateway": (
            "payment_gateway",
            (
                "payment gateway timeout spike",
                "多个终端支付接口 P95 上升",
                "unknown payment status after upstream timeout",
                "支付渠道重试导致重复扣款风险",
                "gateway connection pool and provider latency",
            ),
        ),
        "runbook_coupon_validation": (
            "coupon",
            (
                "coupon validation suddenly rejects eligible users",
                "优惠券显示不可用导致下单下降",
                "voucher lock and release failure",
                "活动券规则缓存版本不一致",
                "discount qualification check incident",
            ),
        ),
        "runbook_inventory_lock": (
            "inventory_lock",
            (
                "inventory lock contention while stock remains",
                "库存充足但预占频繁失败",
                "oversell protection lock timeout",
                "热点 SKU 长事务导致锁冲突",
                "duplicate reservation and delayed release",
            ),
        ),
        "runbook_bot_allocation": (
            "bot_allocation",
            (
                "bot traffic caused experiment SRM",
                "爬虫进入实验分流导致样本不平衡",
                "health probes polluting exposure allocation",
                "anonymous crawler cohort imbalance",
                "filter non-human traffic before experiment analysis",
            ),
        ),
        "runbook_telemetry_duplicate": (
            "telemetry_duplicate",
            (
                "duplicate telemetry events inflate conversion",
                "埋点重复上报导致指标虚高",
                "SDK retry sent the same event twice",
                "message replay requires event deduplication",
                "business orders stable but tracking conversions increased",
            ),
        ),
        "runbook_channel_attribution": (
            "channel_attribution",
            (
                "channel attribution callback delayed",
                "渠道回传延迟导致自然流量占比升高",
                "paid conversions temporarily classified as direct",
                "广告平台补数后渠道结构恢复",
                "attribution queue backlog investigation",
            ),
        ),
        "runbook_metric_drift": (
            "metric_drift",
            (
                "metric definition drift across dashboards",
                "同一实验不同看板指标口径不一致",
                "denominator and dedup key changed during experiment",
                "SQL version changed payment conversion definition",
                "event time processing time metric mismatch",
            ),
        ),
        "runbook_guardrail": (
            "guardrail",
            (
                "experiment guardrail refund rate regressed",
                "主指标提升但投诉率明显恶化",
                "variant improved conversion and increased crashes",
                "guardrail threshold requires stopping rollout",
                "护栏指标异常是否应暂停实验",
            ),
        ),
        "runbook_exposure_flag": (
            "exposure_flag",
            (
                "Feature Flag does not match exposure record",
                "用户看到的变体和曝光日志不一致",
                "anonymous login identity changed experiment bucket",
                "stale CDN config caused wrong flag assignment",
                "duplicate exposure after app resume",
            ),
        ),
    }
    boundary_requirements = {
        "Universal Link and payment callback investigation": ("Universal Link", "脱敏测试账号"),
        "message replay requires event deduplication": ("业务幂等键", "误删率"),
        "stale CDN config caused wrong flag assignment": ("最终行为", "离线重放"),
    }
    rows: list[RetrievalQuery] = []
    for document_id, (category, variants) in families.items():
        for query_index, query in enumerate(variants, start=1):
            rows.append(
                RetrievalQuery(
                    id=f"{category}-{query_index:02d}",
                    text=query,
                    relevance={document_id: 3},
                    category=category,
                    required_context=boundary_requirements.get(query, ()),
                )
            )
    rows.extend(_multi_relevance_queries())
    rows.extend(_no_answer_queries())
    return tuple(rows)


def _multi_relevance_queries() -> tuple[RetrievalQuery, ...]:
    cases = (
        (
            "multi-android-gateway",
            "Android rollout后结算失败，同时支付网关 upstream timeout 激增",
            {"runbook_android_payment": 3, "runbook_payment_gateway": 2},
            "android_payment",
        ),
        (
            "multi-ios-gateway",
            "iOS payment callback丢失并伴随支付渠道P95上升",
            {"runbook_ios_payment": 3, "runbook_payment_gateway": 2},
            "ios_payment",
        ),
        (
            "multi-inventory-lock",
            "库存仍有余量但预占锁频繁超时，随后活动商品显示售罄",
            {"runbook_inventory_lock": 3, "runbook_inventory": 2},
            "inventory_lock",
        ),
        (
            "multi-bot-srm",
            "爬虫流量进入实验后出现sample ratio mismatch",
            {"runbook_bot_allocation": 3, "runbook_srm": 2},
            "bot_allocation",
        ),
        (
            "multi-telemetry-metric",
            "支付事件上报减少，同时两个看板的转化率分母口径不一致",
            {"runbook_telemetry": 3, "runbook_metric_drift": 2},
            "telemetry",
        ),
        (
            "multi-duplicate-metric",
            "SDK重试导致事件重复，数仓去重键变化后指标进一步偏高",
            {"runbook_telemetry_duplicate": 3, "runbook_metric_drift": 2},
            "telemetry_duplicate",
        ),
        (
            "multi-attribution-mix",
            "渠道回传队列积压，付费转化暂时被归到自然流量并改变channel mix",
            {"runbook_channel_attribution": 3, "runbook_channel_mix": 2},
            "channel_attribution",
        ),
        (
            "multi-flag-android",
            "Android新版本中用户实际看到的Feature Flag与曝光日志不一致",
            {"runbook_exposure_flag": 3, "runbook_android_payment": 1},
            "exposure_flag",
        ),
        (
            "multi-coupon-lock",
            "优惠券校验通过后下单仍失败，库存预占锁出现大量超时",
            {"runbook_coupon_validation": 3, "runbook_inventory_lock": 2},
            "coupon",
        ),
        (
            "multi-guardrail-android",
            "Android发布后转化提升但崩溃率和退款率越过实验护栏",
            {"runbook_guardrail": 3, "runbook_android_payment": 2},
            "guardrail",
        ),
    )
    return tuple(
        RetrievalQuery(id=query_id, text=text, relevance=relevance, category=category)
        for query_id, text, relevance, category in cases
    )


def _no_answer_queries() -> tuple[RetrievalQuery, ...]:
    cases = (
        ("no-answer-infra-01", "图片CDN的TLS证书过期导致静态资源无法加载", "unrelated_infrastructure"),
        ("no-answer-infra-02", "用户画像数据库主从复制延迟持续升高", "unrelated_infrastructure"),
        ("no-answer-infra-03", "推荐服务CPU饱和并发生频繁Full GC", "unrelated_infrastructure"),
        ("no-answer-infra-04", "内部DNS解析失败导致服务发现异常", "unrelated_infrastructure"),
        ("no-answer-infra-05", "对象存储上传大文件时返回签名校验失败", "unrelated_infrastructure"),
        ("no-answer-product-01", "登录OAuth refresh token提前过期", "unrelated_product"),
        ("no-answer-product-02", "搜索结果索引更新延迟导致新品不可见", "unrelated_product"),
        ("no-answer-product-03", "推送通知在部分厂商设备上无法送达", "unrelated_product"),
        ("no-answer-product-04", "客服工单路由到了错误的业务队列", "unrelated_product"),
        ("no-answer-product-05", "视频转码任务长时间停留在排队状态", "unrelated_product"),
        ("no-answer-ops-01", "Kubernetes节点磁盘inode耗尽", "unrelated_operations"),
        ("no-answer-ops-02", "Kafka邮件消费者积压但实验指标正常", "unrelated_operations"),
        ("no-answer-ops-03", "用户中心schema migration发生DDL死锁", "unrelated_operations"),
        ("no-answer-ops-04", "日志采集Agent证书轮换失败", "unrelated_operations"),
        ("no-answer-ops-05", "备份任务超过维护窗口且未生成快照", "unrelated_operations"),
    )
    return tuple(
        RetrievalQuery(id=query_id, text=text, relevance={}, category=category)
        for query_id, text, category in cases
    )


def _distractor_documents(count: int) -> list[RunbookDocument]:
    return [
        RunbookDocument(
            id=f"runbook_distractor_{index:03d}",
            title=f"Generic experiment operations procedure {index}",
            kind="runbook",
            version="2026.08.1" if index % 4 else "2025.12.0",
            source="benchmark_fixture",
            source_path=f"benchmark/distractor-{index:03d}.md",
            tags={"product": "forensics", "domain": "generic", "scenario": "distractor"},
            content=(
                f"# Generic experiment operations procedure {index}\n\n"
                "## Scope and evidence\n\n"
                "This generic procedure covers an unrelated operational topic. Validate observations, "
                "timestamps, ownership, data freshness, and independent evidence before proposing action. "
                f"The fixture identifier is generic-topic-{index:03d}; it must not match a named incident family.\n\n"
                "## Diagnosis\n\n"
                "Compare control and treatment windows, retain conflicting evidence, and document why each "
                "hypothesis remains active or is rejected. Do not infer causality from temporal proximity alone. "
                "Escalate when required data is unavailable or when the impact crosses a predefined threshold.\n\n"
                "## Governance\n\n"
                "Any mutation requires explicit approval, an audit record, a reversible plan, and post-action "
                "verification. Close the investigation only after the expected signals remain stable across "
                "multiple windows and no protected guardrail has regressed."
            ),
        )
        for index in range(count)
    ]


def _record_retrieval_scores(
    target: dict[str, list[float]],
    ranking: list[str],
    results: list[Any],
    relevance: dict[str, int],
    required_context: tuple[str, ...],
) -> None:
    relevant = set(relevance)
    target["h1"].append(_hit(ranking, relevant, 1))
    target["h3"].append(_hit(ranking, relevant, 3))
    target["h5"].append(_hit(ranking, relevant, PRODUCTION_TOP_K))
    target["recall"].append(
        len(set(ranking[:PRODUCTION_TOP_K]).intersection(relevant)) / len(relevant)
    )
    rank = next(
        (
            position
            for position, item in enumerate(ranking[:PRODUCTION_TOP_K], start=1)
            if item in relevant
        ),
        None,
    )
    target["mrr"].append(0.0 if rank is None else 1.0 / rank)
    target["ndcg"].append(_graded_ndcg_at_k(ranking, relevance, PRODUCTION_TOP_K))
    if required_context:
        top_content = results[0].content if results and results[0].document_id in relevant else ""
        target["boundary"].append(float(all(term in top_content for term in required_context)))


def _hit(ranking: list[str], relevant: set[str], k: int) -> float:
    return float(bool(set(ranking[:k]).intersection(relevant)))


def _graded_ndcg_at_k(ranking: list[str], relevance: dict[str, int], k: int) -> float:
    seen: set[str] = set()
    dcg = 0.0
    for position, item in enumerate(ranking[:k], start=1):
        grade = 0 if item in seen else relevance.get(item, 0)
        dcg += ((2.0**grade) - 1.0) / log2(position + 1)
        seen.add(item)
    ideal_grades = sorted(relevance.values(), reverse=True)[:k]
    ideal = sum(
        ((2.0**grade) - 1.0) / log2(position + 1)
        for position, grade in enumerate(ideal_grades, start=1)
    )
    return dcg / ideal if ideal else 1.0


def _comparison(
    metric: str,
    baseline: list[float],
    current: list[float],
    clusters: list[str],
    seed: int,
    *,
    direction: MetricDirection = MetricDirection.HIGHER_IS_BETTER,
    units: str = "proportion",
) -> MetricComparison:
    interval = paired_cluster_bootstrap_delta(
        baseline,
        current,
        clusters=clusters,
        samples=2_000,
        seed=seed,
    )
    unique_clusters = list(dict.fromkeys(clusters))

    return MetricComparison.from_values(
        metric=metric,
        direction=direction,
        baseline_name="current_hybrid_no_rerank",
        baseline_value=_macro_cluster_average(baseline, clusters),
        current_name="current_hybrid_with_rerank",
        current_value=_macro_cluster_average(current, clusters),
        ci95_low=interval.low,
        ci95_high=interval.high,
        sample_size=len(unique_clusters),
        units=units,
    )


def _point_comparison(
    metric: str,
    baseline: float,
    current: float,
    sample_size: int,
    *,
    units: str,
) -> MetricComparison:
    return MetricComparison.from_values(
        metric=metric,
        direction=MetricDirection.LOWER_IS_BETTER,
        baseline_name="current_hybrid_no_rerank",
        baseline_value=baseline,
        current_name="current_hybrid_with_rerank",
        current_value=current,
        ci95_low=None,
        ci95_high=None,
        sample_size=sample_size,
        units=units,
    )


def _score_summary(
    scores: dict[str, list[float]],
    clusters: list[str],
    no_answer_false_positives: list[float],
) -> dict[str, float]:
    return {
        "hit_at_1": _macro_cluster_average(scores["h1"], clusters),
        "hit_at_3": _macro_cluster_average(scores["h3"], clusters),
        "hit_at_5": _macro_cluster_average(scores["h5"], clusters),
        "recall_at_5": _macro_cluster_average(scores["recall"], clusters),
        "mrr_at_5": _macro_cluster_average(scores["mrr"], clusters),
        "graded_ndcg_at_5": _macro_cluster_average(scores["ndcg"], clusters),
        "no_answer_false_positive_rate_at_5": (
            sum(no_answer_false_positives) / len(no_answer_false_positives)
        ),
    }


def _percentile(values: list[float], percentile: int) -> float:
    if not values:
        raise ValueError("Percentile requires at least one value")
    ordered = sorted(values)
    position = (len(ordered) - 1) * percentile / 100.0
    lower = int(position)
    upper = min(lower + 1, len(ordered) - 1)
    weight = position - lower
    return ordered[lower] * (1.0 - weight) + ordered[upper] * weight


def _macro_cluster_average(values: list[float], clusters: list[str]) -> float:
    unique_clusters = list(dict.fromkeys(clusters))
    grouped = {
        cluster: [
            value
            for value, item_cluster in zip(values, clusters, strict=True)
            if item_cluster == cluster
        ]
        for cluster in unique_clusters
    }
    return sum(sum(items) / len(items) for items in grouped.values()) / len(grouped)
