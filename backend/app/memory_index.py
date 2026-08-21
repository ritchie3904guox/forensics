from __future__ import annotations

from collections import Counter
from datetime import datetime, timezone
from hashlib import sha256
from math import exp
import re
from typing import Any, Callable, Mapping, Protocol
from uuid import NAMESPACE_URL, uuid5

import jieba
from qdrant_client import models

from app.incident_memory import IncidentMemory, MemorySearchResult


MEMORY_DENSE_VECTOR = "dense"
MEMORY_SPARSE_VECTOR = "sparse"


class MemoryDenseEncoder(Protocol):
    model_name: str
    dimension: int

    def encode(self, texts: list[str]) -> list[list[float]]: ...


def _tokens(text: str) -> list[str]:
    chinese = [token.strip().lower() for token in jieba.cut_for_search(text) if token.strip()]
    latin = re.findall(r"[a-zA-Z0-9_.-]+", text.lower())
    return list(dict.fromkeys(chinese + latin)) or ["__empty__"]


def _sparse(text: str) -> models.SparseVector:
    frequencies = Counter(_tokens(text))
    weighted: dict[int, float] = {}
    for token, frequency in frequencies.items():
        index = int.from_bytes(sha256(token.encode("utf-8")).digest()[:4], "big")
        weighted[index] = weighted.get(index, 0.0) + float(frequency)
    ordered = sorted(weighted.items())
    return models.SparseVector(
        indices=[index for index, _ in ordered],
        values=[value for _, value in ordered],
    )


class QdrantIncidentMemoryIndex:
    """Incremental dense+sparse memory index; MySQL remains the source of truth."""

    def __init__(
        self,
        *,
        client: Any,
        collection_name: str,
        dense_encoder: MemoryDenseEncoder,
        now=lambda: datetime.now(timezone.utc),
        recency_half_life_days: float = 30.0,
        reranker: Callable[[str, list[IncidentMemory]], list[float]] | None = None,
    ):
        if recency_half_life_days <= 0:
            raise ValueError("Memory recency half-life must be positive")
        self.client = client
        self.collection_name = collection_name
        self.dense_encoder = dense_encoder
        self.now = now
        self.recency_half_life_days = recency_half_life_days
        self.reranker = reranker

    def upsert(self, memory: IncidentMemory) -> None:
        self._ensure_collection()
        vector = self.dense_encoder.encode([memory.text])[0]
        if len(vector) != self.dense_encoder.dimension:
            raise ValueError("Memory dense encoder returned an unexpected vector dimension")
        self.client.upsert(
            collection_name=self.collection_name,
            points=[
                models.PointStruct(
                    id=str(uuid5(NAMESPACE_URL, f"memory:{memory.id}")),
                    vector={
                        MEMORY_DENSE_VECTOR: vector,
                        MEMORY_SPARSE_VECTOR: _sparse(memory.text),
                    },
                    payload=_memory_payload(memory),
                )
            ],
            wait=True,
        )

    def rebuild(self, memories: list[IncidentMemory]) -> None:
        if self.client.collection_exists(self.collection_name):
            self.client.delete_collection(self.collection_name)
        self._ensure_collection()
        for memory in memories:
            self.upsert(memory)

    def search(
        self,
        query: str,
        *,
        tags: dict[str, str] | None = None,
        limit: int = 5,
    ) -> list[MemorySearchResult]:
        if not query.strip():
            raise ValueError("Memory query must not be empty")
        if limit < 1 or limit > 20:
            raise ValueError("Memory search limit must be between 1 and 20")
        if not self.client.collection_exists(self.collection_name):
            return []
        dense = self.dense_encoder.encode([query])[0]
        conditions = [
            models.FieldCondition(key=f"tags.{key}", match=models.MatchValue(value=value))
            for key, value in (tags or {}).items()
        ]
        candidate_limit = max(12, limit * 4)
        response = self.client.query_points(
            collection_name=self.collection_name,
            prefetch=[
                models.Prefetch(
                    query=_sparse(query),
                    using=MEMORY_SPARSE_VECTOR,
                    limit=candidate_limit,
                    filter=models.Filter(must=conditions),
                ),
                models.Prefetch(
                    query=dense,
                    using=MEMORY_DENSE_VECTOR,
                    limit=candidate_limit,
                    filter=models.Filter(must=conditions),
                ),
            ],
            query=models.RrfQuery(rrf=models.Rrf()),
            limit=candidate_limit,
            with_payload=True,
        )
        now = self.now()
        candidates: list[tuple[Any, IncidentMemory]] = []
        for point in response.points:
            memory = _payload_memory(dict(point.payload or {}))
            if memory.verification == "superseded":
                continue
            if (
                memory.verification in {"candidate", "provisional"}
                and memory.expires_at is not None
                and memory.expires_at <= now
            ):
                continue
            candidates.append((point, memory))
        rerank_scores = (
            self.reranker(query, [memory for _, memory in candidates])
            if self.reranker
            else [0.0] * len(candidates)
        )
        if len(rerank_scores) != len(candidates):
            raise ValueError("Memory reranker result count does not match candidates")
        scored = []
        for (point, memory), rerank_score in zip(candidates, rerank_scores, strict=True):
            age_days = max(0.0, (now - memory.created_at).total_seconds() / 86_400)
            recency = 0.7 + 0.3 * exp(-age_days / self.recency_half_life_days)
            verification = {
                "stable": 1.3,
                "verified": 1.15,
                "candidate": 0.65,
                "provisional": 0.65,
            }.get(memory.verification, 0.0)
            score = (
                float(point.score) + 0.05 * float(rerank_score)
            ) * verification * (0.7 + 0.3 * memory.confidence) * recency
            scored.append(
                MemorySearchResult(
                    memory=memory,
                    score=score,
                    lexical_rank=None,
                    dense_rank=None,
                    verification_label=memory.verification,
                )
            )
        return sorted(scored, key=lambda item: item.score, reverse=True)[:limit]

    def _ensure_collection(self) -> None:
        if self.client.collection_exists(self.collection_name):
            return
        self.client.create_collection(
            collection_name=self.collection_name,
            vectors_config={
                MEMORY_DENSE_VECTOR: models.VectorParams(
                    size=self.dense_encoder.dimension,
                    distance=models.Distance.COSINE,
                )
            },
            sparse_vectors_config={MEMORY_SPARSE_VECTOR: models.SparseVectorParams()},
        )


def _memory_payload(memory: IncidentMemory) -> dict[str, Any]:
    return {
        "memory_id": memory.id,
        "text": memory.text,
        "memory_type": memory.memory_type,
        "verification": memory.verification,
        "confidence": memory.confidence,
        "provenance_ids": list(memory.provenance_ids),
        "tags": memory.tags,
        "created_at": memory.created_at.isoformat(),
        "expires_at": memory.expires_at.isoformat() if memory.expires_at else None,
        "semantic_key": memory.semantic_key,
        "support_investigation_ids": list(memory.support_investigation_ids),
        "verified_support_investigation_ids": list(
            memory.verified_support_investigation_ids
        ),
        "supersedes_id": memory.supersedes_id,
    }


def _payload_memory(payload: Mapping[str, Any]) -> IncidentMemory:
    created_at = datetime.fromisoformat(str(payload["created_at"]))
    expires_at = (
        datetime.fromisoformat(str(payload["expires_at"]))
        if payload.get("expires_at")
        else None
    )
    return IncidentMemory(
        id=str(payload["memory_id"]),
        text=str(payload["text"]),
        memory_type=str(payload["memory_type"]),
        verification=str(payload["verification"]),
        confidence=float(payload["confidence"]),
        provenance_ids=tuple(str(item) for item in payload.get("provenance_ids", [])),
        tags={str(key): str(value) for key, value in dict(payload.get("tags", {})).items()},
        created_at=created_at,
        expires_at=expires_at,
        semantic_key=str(payload.get("semantic_key", "")),
        support_investigation_ids=tuple(
            str(item) for item in payload.get("support_investigation_ids", [])
        ),
        verified_support_investigation_ids=tuple(
            str(item)
            for item in payload.get("verified_support_investigation_ids", [])
        ),
        supersedes_id=(str(payload["supersedes_id"]) if payload.get("supersedes_id") else None),
    )
