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
    """Injected in-memory retrieval used by tests, mocks, and historical baselines."""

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
        passages = [
            f"{self._documents[chunk.document_id].title}\n{chunk.text}"
            for chunk in chunks
        ]

        bm25 = BM25Okapi([_tokens(passage) for passage in passages])
        lexical_scores = list(bm25.get_scores(_tokens(query)))
        lexical_order = sorted(range(len(chunks)), key=lambda index: lexical_scores[index], reverse=True)
        lexical_ranks = {index: rank for rank, index in enumerate(lexical_order, start=1)}

        query_vector = self.dense_encoder(query)
        dense_scores = [_cosine(query_vector, self.dense_encoder(passage)) for passage in passages]
        dense_order = sorted(range(len(chunks)), key=lambda index: dense_scores[index], reverse=True)
        dense_ranks = {index: rank for rank, index in enumerate(dense_order, start=1)}
        rerank_scores = self.reranker(query, passages) if self.reranker else [0.0] * len(chunks)
        title_scores = overlap_reranker(
            query,
            [self._documents[chunk.document_id].title for chunk in chunks],
        )
        if len(rerank_scores) != len(chunks):
            raise ValueError("Reranker returned a score count that does not match passages")

        grouped: dict[str, list[tuple[int, float]]] = {}
        for index, chunk in enumerate(chunks):
            rrf = 1 / (60 + lexical_ranks[index]) + 1 / (60 + dense_ranks[index])
            score = rrf + 0.05 * rerank_scores[index] + 0.05 * title_scores[index]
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
    from app.runbook_index import load_runbooks

    return [
        KnowledgeDocument(
            id=document.id,
            title=document.title,
            text=document.content,
            tags={"doc_type": document.kind, **document.tags},
            version=document.version,
            source=document.source,
            synthetic=False,
        )
        for document in load_runbooks()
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
