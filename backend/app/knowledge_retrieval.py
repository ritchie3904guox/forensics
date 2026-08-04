from __future__ import annotations

from dataclasses import dataclass
from hashlib import sha256
from math import sqrt
import re
from typing import Callable

import jieba
from rank_bm25 import BM25Okapi


@dataclass(frozen=True)
class KnowledgeDocument:
    id: str
    title: str
    text: str
    tags: dict[str, str]
    version: str
    source: str
    synthetic: bool = True


@dataclass(frozen=True)
class KnowledgeChunk:
    id: str
    document_id: str
    text: str
    position: int


@dataclass(frozen=True)
class KnowledgeSearchResult:
    document: KnowledgeDocument
    score: float
    lexical_rank: int | None
    dense_rank: int | None
    rerank_score: float | None
    snippets: tuple[str, ...]
    citations: tuple[str, ...]


def _tokens(text: str) -> list[str]:
    chinese = [token.strip().lower() for token in jieba.cut_for_search(text) if token.strip()]
    latin = re.findall(r"[a-zA-Z0-9_.-]+", text.lower())
    return list(dict.fromkeys(chinese + latin))


def _cosine(left: list[float], right: list[float]) -> float:
    if len(left) != len(right):
        raise ValueError("Dense vectors must have the same dimension")
    denominator = sqrt(sum(value * value for value in left)) * sqrt(sum(value * value for value in right))
    return sum(a * b for a, b in zip(left, right, strict=True)) / denominator if denominator else 0.0


def deterministic_dense_encoder(text: str, *, dimensions: int = 128) -> list[float]:
    vector = [0.0] * dimensions
    for token in _tokens(text):
        digest = sha256(token.encode("utf-8")).digest()
        bucket = int.from_bytes(digest[:4], "big") % dimensions
        vector[bucket] += -1.0 if digest[4] & 1 else 1.0
    return vector


def overlap_reranker(query: str, passages: list[str]) -> list[float]:
    query_tokens = set(_tokens(query))
    denominator = max(1, len(query_tokens))
    return [len(query_tokens.intersection(_tokens(passage))) / denominator for passage in passages]


class HybridKnowledgeIndex:
    def __init__(
        self,
        *,
        dense_encoder: Callable[[str], list[float]],
        reranker: Callable[[str, list[str]], list[float]] | None = None,
        chunk_characters: int = 240,
    ):
        self.dense_encoder = dense_encoder
        self.reranker = reranker
        self.chunk_characters = chunk_characters
        self._documents: dict[str, KnowledgeDocument] = {}
        self._chunks: list[KnowledgeChunk] = []

    def add_documents(self, documents: list[KnowledgeDocument]) -> None:
        for document in documents:
            self._documents[document.id] = document
            self._chunks = [chunk for chunk in self._chunks if chunk.document_id != document.id]
            self._chunks.extend(self._chunk(document))

    def search(
        self,
        query: str,
        *,
        filters: dict[str, str] | None = None,
        limit: int = 3,
    ) -> list[KnowledgeSearchResult]:
        if not query.strip():
            raise ValueError("Knowledge query must not be empty")
        if limit < 1 or limit > 10:
            raise ValueError("Knowledge search limit must be between 1 and 10")
        filters = filters or {}
        document_ids = {
            document.id
            for document in self._documents.values()
            if all(document.tags.get(key) == value for key, value in filters.items())
        }
        chunks = [chunk for chunk in self._chunks if chunk.document_id in document_ids]
        if not chunks:
            return []

        bm25 = BM25Okapi([_tokens(chunk.text) for chunk in chunks])
        lexical_scores = list(bm25.get_scores(_tokens(query)))
        lexical_order = sorted(range(len(chunks)), key=lambda index: lexical_scores[index], reverse=True)
        lexical_ranks = {index: rank for rank, index in enumerate(lexical_order, start=1)}

        query_vector = self.dense_encoder(query)
        dense_scores = [_cosine(query_vector, self.dense_encoder(chunk.text)) for chunk in chunks]
        dense_order = sorted(range(len(chunks)), key=lambda index: dense_scores[index], reverse=True)
        dense_ranks = {index: rank for rank, index in enumerate(dense_order, start=1)}
        rerank_scores = self.reranker(query, [chunk.text for chunk in chunks]) if self.reranker else [0.0] * len(chunks)
        if len(rerank_scores) != len(chunks):
            raise ValueError("Reranker returned a score count that does not match passages")

        grouped: dict[str, list[tuple[int, float]]] = {}
        for index, chunk in enumerate(chunks):
            rrf = 1 / (60 + lexical_ranks[index]) + 1 / (60 + dense_ranks[index])
            score = rrf + 0.05 * rerank_scores[index]
            grouped.setdefault(chunk.document_id, []).append((index, score))

        results: list[KnowledgeSearchResult] = []
        for document_id, entries in grouped.items():
            best_entries = sorted(entries, key=lambda item: item[1], reverse=True)[:2]
            best_indexes = [index for index, _ in best_entries]
            results.append(
                KnowledgeSearchResult(
                    document=self._documents[document_id],
                    score=best_entries[0][1],
                    lexical_rank=min(lexical_ranks[index] for index, _ in entries),
                    dense_rank=min(dense_ranks[index] for index, _ in entries),
                    rerank_score=max(rerank_scores[index] for index, _ in entries) if self.reranker else None,
                    snippets=tuple(chunks[index].text for index in best_indexes),
                    citations=tuple(chunks[index].id for index in best_indexes),
                )
            )
        return sorted(results, key=lambda item: item.score, reverse=True)[:limit]

    def _chunk(self, document: KnowledgeDocument) -> list[KnowledgeChunk]:
        paragraphs = [part.strip() for part in re.split(r"\n+", document.text) if part.strip()]
        chunks: list[str] = []
        for paragraph in paragraphs:
            if len(paragraph) <= self.chunk_characters:
                chunks.append(paragraph)
                continue
            chunks.extend(
                paragraph[offset : offset + self.chunk_characters]
                for offset in range(0, len(paragraph), self.chunk_characters)
            )
        return [
            KnowledgeChunk(
                id=f"{document.id}#chunk-{position}",
                document_id=document.id,
                text=text,
                position=position,
            )
            for position, text in enumerate(chunks, start=1)
        ]


def generate_synthetic_knowledge() -> list[KnowledgeDocument]:
    base = {"doc_type": "runbook", "product": "experimentops"}
    return [
        KnowledgeDocument(
            id="runbook_android_payment",
            title="Android 发布后支付转化异常排查",
            text=(
                "先按平台和 App 版本切片，确认异常是否集中在 Android，并核对异常开始时间。\n"
                "查询最近六小时发布记录、支付错误与用户反馈；发布时间一致且 iOS 正常时，可形成客户端回归假设。\n"
                "回滚版本属于高风险动作，必须经过人工审批。执行后继续观察支付成功率和错误率，恢复后才能关闭调查。"
            ),
            tags={**base, "domain": "payment", "scenario": "android_release"},
            version="2026.08.1",
            source="repository_generated",
        ),
        KnowledgeDocument(
            id="runbook_inventory",
            title="促销库存耗尽排查",
            text=(
                "当加购正常但下单或支付突然下降时，检查促销 SKU 的可售库存和锁库存失败。\n"
                "对照活动开始时间、库存耗尽时间与漏斗断点，避免把供给问题误判为实验策略问题。\n"
                "暂停实验变体必须人工审批，并在补库存或暂停后验证下单漏斗恢复。"
            ),
            tags={**base, "domain": "inventory", "scenario": "inventory_depletion"},
            version="2026.08.1",
            source="repository_generated",
        ),
        KnowledgeDocument(
            id="runbook_srm",
            title="实验分流比例异常 SRM 排查",
            text=(
                "在分析转化差异前先执行样本比例失配检验，比较实际 A/B 人数与预期分配。\n"
                "SRM 显著时优先检查分流配置、互斥层、曝光去重和客户端分组逻辑，不继续做业务归因。\n"
                "修复分流后重新开始有效观测窗口，旧窗口只保留为审计证据。"
            ),
            tags={**base, "domain": "allocation", "scenario": "srm"},
            version="2026.08.1",
            source="repository_generated",
        ),
        KnowledgeDocument(
            id="runbook_telemetry",
            title="埋点与指标口径异常排查",
            text=(
                "业务底层成功量稳定而实验指标下降时，核对埋点投递率、消费延迟和指标定义版本。\n"
                "埋点丢失是数据质量问题，不能直接触发暂停实验或回滚业务版本。\n"
                "修复后通过补数结果与原始支付网关计数交叉验证。"
            ),
            tags={**base, "domain": "telemetry", "scenario": "telemetry_loss"},
            version="2026.08.1",
            source="repository_generated",
        ),
        KnowledgeDocument(
            id="runbook_channel_mix",
            title="渠道流量结构变化排查",
            text=(
                "按渠道切片比较流量占比和渠道内转化率，区分渠道质量下降与流量结构迁移。\n"
                "检查投放计划、联盟流量和定向策略在异常窗口是否改变。\n"
                "调整渠道前保存基线，并以相同用户口径验证结构恢复。"
            ),
            tags={**base, "domain": "acquisition", "scenario": "channel_mix"},
            version="2026.08.1",
            source="repository_generated",
        ),
        KnowledgeDocument(
            id="metric_payment_conversion",
            title="支付转化率指标定义",
            text=(
                "支付转化率定义为实验曝光用户中完成支付的去重用户占比。\n"
                "实验分析使用首次曝光归组，支付事件允许二十四小时归因窗口。\n"
                "指标版本变更必须记录生效时间，诊断时不得混用不同定义。"
            ),
            tags={"doc_type": "metric_definition", "product": "experimentops", "domain": "payment"},
            version="2026.08.1",
            source="repository_generated",
        ),
    ]


def build_default_knowledge_index() -> HybridKnowledgeIndex:
    index = HybridKnowledgeIndex(dense_encoder=deterministic_dense_encoder, reranker=overlap_reranker)
    index.add_documents(generate_synthetic_knowledge())
    return index


def build_bge_knowledge_index() -> HybridKnowledgeIndex:
    from app.vector_store import BgeM3Embedder, BgeReranker

    embedder = BgeM3Embedder()
    reranker = BgeReranker()
    index = HybridKnowledgeIndex(
        dense_encoder=lambda text: embedder.encode([text])[0],
        reranker=lambda query, passages: reranker.score(query, passages),
    )
    index.add_documents(generate_synthetic_knowledge())
    return index
