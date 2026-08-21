from __future__ import annotations

from dataclasses import dataclass, replace
from datetime import datetime, timedelta, timezone
from math import exp, sqrt
import re
from typing import Callable, Literal, Protocol
from uuid import uuid4

import jieba
from rank_bm25 import BM25Okapi


VerificationState = Literal["candidate", "provisional", "verified", "stable", "superseded"]
TRUSTED_DIAGNOSIS_EVIDENCE_TYPES = frozenset(
    {"metric", "allocation", "segment", "release", "business_event"}
)


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


@dataclass(frozen=True)
class IncidentMemory:
    id: str
    text: str
    memory_type: str
    verification: VerificationState
    confidence: float
    provenance_ids: tuple[str, ...]
    tags: dict[str, str]
    created_at: datetime
    expires_at: datetime | None = None
    semantic_key: str = ""
    support_investigation_ids: tuple[str, ...] = ()
    verified_support_investigation_ids: tuple[str, ...] = ()
    supersedes_id: str | None = None


@dataclass(frozen=True)
class MemorySearchResult:
    memory: IncidentMemory
    score: float
    lexical_rank: int | None
    dense_rank: int | None
    verification_label: str


@dataclass(frozen=True)
class MemoryConsolidationResult:
    memory: IncidentMemory
    conflict_ids: tuple[str, ...] = ()

    @property
    def requires_human_review(self) -> bool:
        return bool(self.conflict_ids)


class MemoryIndexBackend(Protocol):
    def upsert(self, memory: IncidentMemory) -> None: ...

    def rebuild(self, memories: list[IncidentMemory]) -> None: ...

    def search(
        self,
        query: str,
        *,
        tags: dict[str, str] | None = None,
        limit: int = 5,
    ) -> list[MemorySearchResult]: ...


class MemoryLifecycle:
    def __init__(self, *, now: Callable[[], datetime] = utc_now, candidate_ttl_days: int = 7):
        self.now = now
        self.candidate_ttl_days = candidate_ttl_days

    def from_observation(
        self,
        *,
        text: str,
        evidence_type: str,
        confidence: float,
        provenance_ids: tuple[str, ...],
        tags: dict[str, str],
    ) -> IncidentMemory:
        return self._memory(
            text=text,
            memory_type="provisional_fact",
            verification="provisional",
            confidence=confidence,
            provenance_ids=provenance_ids,
            tags=tags,
            expires=True,
        )

    def from_diagnosis(
        self,
        *,
        text: str,
        confidence: float,
        evidence_types: set[str],
        provenance_ids: tuple[str, ...],
        recovery_verified: bool,
        tags: dict[str, str],
    ) -> IncidentMemory:
        trusted_evidence_types = evidence_types.intersection(
            TRUSTED_DIAGNOSIS_EVIDENCE_TYPES
        )
        verified = (
            recovery_verified
            and confidence >= 0.8
            and len(trusted_evidence_types) >= 2
        )
        return self._memory(
            text=text,
            memory_type="episodic_incident" if verified else "provisional_incident",
            verification="verified" if verified else "provisional",
            confidence=confidence,
            provenance_ids=provenance_ids,
            tags=tags,
            expires=not verified,
        )

    def _memory(
        self,
        *,
        text: str,
        memory_type: str,
        verification: VerificationState,
        confidence: float,
        provenance_ids: tuple[str, ...],
        tags: dict[str, str],
        expires: bool,
    ) -> IncidentMemory:
        created_at = self.now()
        return IncidentMemory(
            id=f"mem_{uuid4().hex[:20]}",
            text=text.strip(),
            memory_type=memory_type,
            verification=verification,
            confidence=max(0.0, min(1.0, confidence)),
            provenance_ids=provenance_ids,
            tags=dict(tags),
            created_at=created_at,
            expires_at=created_at + timedelta(days=self.candidate_ttl_days) if expires else None,
            semantic_key=str(tags.get("semantic_key", "")),
        )


def _tokens(text: str) -> list[str]:
    chinese = [token.strip().lower() for token in jieba.cut_for_search(text) if token.strip()]
    latin = re.findall(r"[a-zA-Z0-9_.-]+", text.lower())
    return list(dict.fromkeys(chinese + latin))


def _cosine(left: list[float], right: list[float]) -> float:
    if len(left) != len(right):
        raise ValueError("Dense vectors must have the same dimension")
    denominator = sqrt(sum(value * value for value in left)) * sqrt(sum(value * value for value in right))
    return sum(a * b for a, b in zip(left, right, strict=True)) / denominator if denominator else 0.0


class IncidentMemoryIndex:
    def __init__(
        self,
        *,
        dense_encoder: Callable[[str], list[float]],
        now: Callable[[], datetime] = utc_now,
        reranker: Callable[[str, list[IncidentMemory]], list[float]] | None = None,
        recency_half_life_days: float = 30.0,
    ):
        self.dense_encoder = dense_encoder
        self.now = now
        self.reranker = reranker
        if recency_half_life_days <= 0:
            raise ValueError("Memory recency half-life must be positive")
        self.recency_half_life_days = recency_half_life_days
        self._items: dict[str, IncidentMemory] = {}

    def add(self, memory: IncidentMemory) -> None:
        self._items[memory.id] = memory

    def upsert(self, memory: IncidentMemory) -> None:
        self.add(memory)

    def rebuild(self, memories: list[IncidentMemory]) -> None:
        self._items = {memory.id: memory for memory in memories}

    def consolidate(self, memory: IncidentMemory) -> MemoryConsolidationResult:
        normalized = " ".join(memory.text.lower().split())
        duplicate = next(
            (
                existing
                for existing in self._items.values()
                if " ".join(existing.text.lower().split()) == normalized
            ),
            None,
        )
        if duplicate:
            provenance = tuple(dict.fromkeys(duplicate.provenance_ids + memory.provenance_ids))
            winner = memory if (
                memory.verification == "verified" and duplicate.verification != "verified"
            ) or memory.confidence >= duplicate.confidence else duplicate
            merged = replace(winner, provenance_ids=provenance)
            self._items.pop(duplicate.id, None)
            self._items[merged.id] = merged
            return MemoryConsolidationResult(merged)

        subject = memory.tags.get("subject")
        predicate = memory.tags.get("predicate")
        value = memory.tags.get("value")
        conflicts = tuple(
            existing.id
            for existing in self._items.values()
            if memory.verification in {"verified", "stable"}
            and existing.verification in {"verified", "stable"}
            and subject
            and predicate
            and existing.tags.get("subject") == subject
            and existing.tags.get("predicate") == predicate
            and existing.tags.get("value") != value
        )
        self._items[memory.id] = memory
        return MemoryConsolidationResult(memory, conflicts)

    def search(
        self,
        query: str,
        *,
        tags: dict[str, str] | None = None,
        limit: int = 5,
    ) -> list[MemorySearchResult]:
        tags = tags or {}
        now = self.now()
        candidates = [
            memory
            for memory in self._items.values()
            if memory.verification != "superseded"
            and not (
                memory.verification in {"candidate", "provisional"}
                and memory.expires_at
                and memory.expires_at <= now
            )
            and all(memory.tags.get(key) == value for key, value in tags.items())
        ]
        if not candidates:
            return []

        corpus = [_tokens(memory.text) for memory in candidates]
        bm25 = BM25Okapi(corpus)
        lexical_scores = list(bm25.get_scores(_tokens(query)))
        lexical_order = sorted(range(len(candidates)), key=lambda index: lexical_scores[index], reverse=True)
        lexical_ranks = {index: rank for rank, index in enumerate(lexical_order, start=1)}

        query_vector = self.dense_encoder(query)
        dense_scores = [_cosine(query_vector, self.dense_encoder(memory.text)) for memory in candidates]
        dense_order = sorted(range(len(candidates)), key=lambda index: dense_scores[index], reverse=True)
        dense_ranks = {index: rank for rank, index in enumerate(dense_order, start=1)}

        rerank_scores = self.reranker(query, candidates) if self.reranker else [0.0] * len(candidates)
        scored: list[MemorySearchResult] = []
        for index, memory in enumerate(candidates):
            verification_weight = {
                "stable": 1.3,
                "verified": 1.15,
                "candidate": 0.65,
                "provisional": 0.65,
            }.get(memory.verification, 0.0)
            rrf = 1 / (60 + lexical_ranks[index]) + 1 / (60 + dense_ranks[index])
            created_at = memory.created_at
            if created_at.tzinfo is None:
                created_at = created_at.replace(tzinfo=timezone.utc)
            age_days = max(0.0, (now - created_at).total_seconds() / 86_400)
            recency_weight = 0.7 + 0.3 * exp(-age_days / self.recency_half_life_days)
            score = (
                verification_weight
                * (rrf + 0.05 * rerank_scores[index])
                * (0.7 + 0.3 * memory.confidence)
                * recency_weight
            )
            scored.append(
                MemorySearchResult(
                    memory=memory,
                    score=score,
                    lexical_rank=lexical_ranks[index],
                    dense_rank=dense_ranks[index],
                    verification_label=memory.verification,
                )
            )
        return sorted(scored, key=lambda result: result.score, reverse=True)[:limit]
