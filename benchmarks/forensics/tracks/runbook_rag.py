from __future__ import annotations

from math import log2
from pathlib import Path
import re
from typing import Any

from qdrant_client import QdrantClient

from app.runbook_index import (
    QdrantRunbookIndex,
    RunbookChunk,
    RunbookDocument,
    RunbookIndexBuilder,
    chunk_runbooks,
    load_runbooks,
)
from benchmarks.forensics.schemas import MetricComparison, MetricDirection
from benchmarks.forensics.scoring.statistics import paired_bootstrap_delta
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


def run_runbook_rag_track(
    *,
    client: QdrantClient | None = None,
    encoder: Any | None = None,
    alias: str = "benchmark_runbooks",
    validate_payload_indexes: bool = False,
) -> TrackResult:
    client = client or QdrantClient(":memory:")
    encoder = encoder or BenchmarkDenseEncoder()
    documents = [*load_runbooks(), *_distractor_documents(44)]
    baseline_alias = f"{alias}_legacy"
    RunbookIndexBuilder(
        client=client,
        alias=baseline_alias,
        dense_encoder=encoder,
        validate_payload_indexes=validate_payload_indexes,
        chunker=_legacy_chunk_runbooks,
        chunking_manifest={
            "schema_version": 1,
            "strategy": "paragraph_fixed_width_no_overlap",
            "max_characters": 480,
            "overlap_characters": 0,
            "heading_context": False,
            "neighbor_expansion_supported": False,
        },
    ).build(documents)
    RunbookIndexBuilder(
        client=client,
        alias=alias,
        dense_encoder=encoder,
        validate_payload_indexes=validate_payload_indexes,
    ).build(documents)
    baseline_index = QdrantRunbookIndex(client=client, alias=baseline_alias, dense_encoder=encoder)
    current_index = QdrantRunbookIndex(client=client, alias=alias, dense_encoder=encoder)
    queries = _queries()

    metric_keys = ("r1", "r3", "r5", "mrr", "ndcg", "version", "boundary", "duplicate")
    baseline_scores = {metric: [] for metric in metric_keys}
    current_scores = {metric: [] for metric in baseline_scores}
    case_rows: list[dict[str, object]] = []
    for query_id, query, relevant_id, category, required_context in queries:
        baseline_results = baseline_index.search(
            query,
            filters={"kind": "runbook"},
            limit=10,
            expand_neighbors=False,
            deduplicate_documents=False,
        )
        current_results = current_index.search(query, filters={"kind": "runbook"}, limit=10)
        baseline_ranking = list(dict.fromkeys(result.document_id for result in baseline_results))
        current_ranking = [result.document_id for result in current_results]
        relevant = {relevant_id}
        _record_retrieval_scores(
            baseline_scores,
            baseline_ranking,
            baseline_results,
            relevant,
            documents,
            required_context,
        )
        _record_retrieval_scores(
            current_scores,
            current_ranking,
            current_results,
            relevant,
            documents,
            required_context,
        )
        case_rows.append(
            {
                "query_id": query_id,
                "category": category,
                "query": query,
                "relevant_document_ids": sorted(relevant),
                "required_context_terms": list(required_context),
                "baseline_top_5": baseline_ranking[:5],
                "current_top_5": current_ranking[:5],
            }
        )

    comparisons = (
        _comparison("recall_at_1", baseline_scores["r1"], current_scores["r1"], 61),
        _comparison("recall_at_3", baseline_scores["r3"], current_scores["r3"], 62),
        _comparison("recall_at_5", baseline_scores["r5"], current_scores["r5"], 63),
        _comparison("mean_reciprocal_rank_at_10", baseline_scores["mrr"], current_scores["mrr"], 64),
        _comparison("ndcg_at_10", baseline_scores["ndcg"], current_scores["ndcg"], 65),
        _comparison("correct_version_at_1_rate", baseline_scores["version"], current_scores["version"], 66),
        _comparison(
            "boundary_context_completeness_at_1",
            baseline_scores["boundary"],
            current_scores["boundary"],
            67,
        ),
        _comparison(
            "duplicate_document_rate_at_5",
            baseline_scores["duplicate"],
            current_scores["duplicate"],
            68,
            direction=MetricDirection.LOWER_IS_BETTER,
        ),
    )
    current_chunks = chunk_runbooks(documents)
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
            "boundary_cases": sum(bool(required) for *_, required in queries),
            "query_categories": sorted({category for _, _, _, category, _ in queries}),
            "encoder": encoder.model_name,
            "client_mode": "in_memory_or_injected_fake_by_default",
            "case_results": case_rows,
            "baseline": "legacy paragraph/480/no-overlap without neighbor expansion",
            "current": "Markdown section/600/conditional-overlap with same-section neighbor expansion",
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


def _queries() -> tuple[tuple[str, str, str, str, tuple[str, ...]], ...]:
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
    rows: list[tuple[str, str, str, str, tuple[str, ...]]] = []
    for document_id, (category, variants) in families.items():
        semantic_seeds = variants[:5]
        for seed_index, seed_query in enumerate(semantic_seeds, start=1):
            for variant_index, template in enumerate(QUERY_VARIANT_TEMPLATES, start=1):
                rows.append(
                    (
                        f"{category}-{seed_index:02d}-{variant_index:02d}",
                        template.format(query=seed_query),
                        document_id,
                        category,
                        boundary_requirements.get(seed_query, ()),
                    )
                )
    return tuple(rows)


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
    relevant: set[str],
    documents: list[RunbookDocument],
    required_context: tuple[str, ...],
) -> None:
    target["r1"].append(_recall(ranking, relevant, 1))
    target["r3"].append(_recall(ranking, relevant, 3))
    target["r5"].append(_recall(ranking, relevant, 5))
    rank = next((position for position, item in enumerate(ranking[:10], start=1) if item in relevant), None)
    target["mrr"].append(0.0 if rank is None else 1.0 / rank)
    dcg = sum((1.0 if item in relevant else 0.0) / log2(position + 1) for position, item in enumerate(ranking[:10], start=1))
    target["ndcg"].append(dcg)
    by_id = {document.id: document for document in documents}
    top = ranking[0] if ranking else ""
    target["version"].append(float(top in relevant and by_id[top].version == "2026.08.1"))
    if required_context:
        top_content = results[0].content if results and results[0].document_id in relevant else ""
        target["boundary"].append(float(all(term in top_content for term in required_context)))
    top_five_documents = [result.document_id for result in results[:5]]
    duplicate_count = len(top_five_documents) - len(set(top_five_documents))
    target["duplicate"].append(duplicate_count / max(len(top_five_documents), 1))


def _recall(ranking: list[str], relevant: set[str], k: int) -> float:
    return len(set(ranking[:k]).intersection(relevant)) / len(relevant)


def _comparison(
    metric: str,
    baseline: list[float],
    current: list[float],
    seed: int,
    *,
    direction: MetricDirection = MetricDirection.HIGHER_IS_BETTER,
) -> MetricComparison:
    interval = paired_bootstrap_delta(baseline, current, samples=1_000, seed=seed)
    return MetricComparison.from_values(
        metric=metric,
        direction=direction,
        baseline_name="legacy_no_overlap_rag",
        baseline_value=sum(baseline) / len(baseline),
        current_name="structured_overlap_rag",
        current_value=sum(current) / len(current),
        ci95_low=interval.low,
        ci95_high=interval.high,
        sample_size=len(current),
        units="proportion",
    )
