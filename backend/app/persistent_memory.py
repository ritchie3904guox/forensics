from __future__ import annotations

from collections.abc import Iterable
from dataclasses import replace
from datetime import timezone
from hashlib import sha256
import json
from typing import Any
from uuid import uuid4

from sqlalchemy import or_, select

from app.experiment_data import ExperimentData
from app.experiment_store import (
    ExperimentStore,
    IncidentMemoryRecord,
    MemoryConflictRecord,
    MemorySupportRecord,
    OutboxEventRecord,
    utc_now,
)
from app.incident_memory import (
    IncidentMemory,
    IncidentMemoryIndex,
    MemoryIndexBackend,
    MemoryLifecycle,
    MemorySearchResult,
)
from app.investigation_agent import InvestigationResult
from app.knowledge_retrieval import deterministic_dense_encoder, overlap_reranker


_STABLE_SUPPORT_THRESHOLD = 3
_MEMORY_SCOPE_VERSION = "checkout_conversion:v1"
_VERIFIED_STATES = frozenset({"verified", "stable"})
_CANDIDATE_STATES = frozenset({"candidate", "provisional"})


def _normalized(text: str) -> str:
    return " ".join(text.lower().split())


def _semantic_key(memory: IncidentMemory) -> str:
    return memory.semantic_key or str(memory.tags.get("semantic_key", ""))


def _fingerprint(memory: IncidentMemory) -> str:
    semantic_key = _semantic_key(memory)
    subject = str(memory.tags.get("subject", ""))
    memory_scope = str(memory.tags.get("memory_scope", subject))
    predicate = str(memory.tags.get("predicate", ""))
    identity = (
        f"correction:{memory.supersedes_id}:{memory.id}"
        if memory.supersedes_id
        else (
            f"semantic:{memory_scope}:{predicate}:{semantic_key}"
            if semantic_key
            else f"text:{_normalized(memory.text)}"
        )
    )
    return sha256(identity.encode("utf-8")).hexdigest()


def diagnosis_memory_tags(*, experiment_id: str, root_cause: str) -> dict[str, str]:
    """Return the reusable business scope for checkout-conversion diagnoses."""
    reusable_scope = f"forensics:{_MEMORY_SCOPE_VERSION}"
    return {
        "product": "forensics",
        "experiment_id": experiment_id,
        "metric": "checkout_conversion",
        "memory_scope": _MEMORY_SCOPE_VERSION,
        "subject": f"experiment:{experiment_id}",
        "predicate": "root_cause",
        "value": root_cause,
        "semantic_key": f"{reusable_scope}:root_cause:{root_cause}",
    }


def build_memory_queries(experiment: ExperimentData) -> tuple[str, ...]:
    """Build complementary retrieval queries from the current public incident data."""
    control_rate = experiment.control.payment_rate
    treatment_rate = experiment.treatment.payment_rate
    direction = "dropped below" if treatment_rate < control_rate else "differed from"
    primary = (
        f"{experiment.name} payment conversion {direction} control "
        f"({treatment_rate:.4f} vs {control_rate:.4f})"
    )

    affected_slices = []
    grouped: dict[tuple[str, str], dict[str, float]] = {}
    for item in experiment.slices:
        grouped.setdefault((item.dimension, item.value), {})[item.variant] = (
            item.counts.payment_rate
        )
    for (dimension, value), rates in grouped.items():
        treatment = rates.get("treatment")
        reference = rates.get("control", control_rate)
        if treatment is not None and treatment < reference * 0.95:
            affected_slices.append(f"{dimension}={value}")
    segment = (
        " ".join([experiment.name, "affected segments", *affected_slices[:6]]).strip()
        if affected_slices
        else ""
    )

    signal_parts = []
    for signal in experiment.signals[:6]:
        details = " ".join(
            f"{key}={value}" for key, value in sorted(signal.details.items())
        )
        signal_parts.append(
            " ".join(
                part
                for part in (signal.signal_type, signal.title, details)
                if part
            )
        )
    events = (
        " ".join([experiment.name, "recent events", *signal_parts]).strip()
        if signal_parts
        else ""
    )
    return tuple(dict.fromkeys(query for query in (primary, segment, events) if query))


def _record_to_memory(record: IncidentMemoryRecord) -> IncidentMemory:
    created_at = record.created_at
    expires_at = record.expires_at
    if created_at.tzinfo is None:
        created_at = created_at.replace(tzinfo=timezone.utc)
    if expires_at is not None and expires_at.tzinfo is None:
        expires_at = expires_at.replace(tzinfo=timezone.utc)
    return IncidentMemory(
        id=record.id,
        text=record.text,
        memory_type=record.memory_type,
        verification=record.verification,
        confidence=record.confidence,
        provenance_ids=tuple(record.provenance_ids or []),
        tags=dict(record.tags or {}),
        created_at=created_at,
        expires_at=expires_at,
        semantic_key=record.semantic_key,
        support_investigation_ids=tuple(record.support_investigation_ids or []),
        verified_support_investigation_ids=tuple(
            record.verified_support_investigation_ids or []
        ),
        supersedes_id=record.supersedes_id,
    )


class PersistentIncidentMemoryRepository:
    def __init__(
        self,
        store: ExperimentStore,
        lifecycle: MemoryLifecycle | None = None,
        *,
        index: MemoryIndexBackend | None = None,
    ):
        self.store = store
        self.lifecycle = lifecycle or MemoryLifecycle()
        self.index = index or IncidentMemoryIndex(
            dense_encoder=deterministic_dense_encoder,
            reranker=lambda prompt, memories: overlap_reranker(
                prompt,
                [item.text for item in memories],
            ),
        )

    def record(self, memory: IncidentMemory, *, investigation_id: str) -> IncidentMemoryRecord:
        fingerprint = _fingerprint(memory)
        with self.store.session_factory.begin() as db:
            stored = db.scalar(
                select(IncidentMemoryRecord).where(IncidentMemoryRecord.fingerprint == fingerprint)
            )
            is_new = stored is None
            changed = False
            if stored is None:
                support_ids = list(
                    dict.fromkeys((*memory.support_investigation_ids, investigation_id))
                )
                verified_support_ids = (
                    support_ids if memory.verification in _VERIFIED_STATES else []
                )
                stored = IncidentMemoryRecord(
                    id=memory.id,
                    fingerprint=fingerprint,
                    investigation_id=investigation_id,
                    text=memory.text,
                    memory_type=memory.memory_type,
                    verification=memory.verification,
                    confidence=memory.confidence,
                    provenance_ids=list(memory.provenance_ids),
                    tags=memory.tags,
                    created_at=memory.created_at,
                    expires_at=memory.expires_at,
                    semantic_key=_semantic_key(memory),
                    support_count=len(support_ids),
                    support_investigation_ids=support_ids,
                    verified_support_investigation_ids=verified_support_ids,
                    supersedes_id=memory.supersedes_id,
                    revision=1,
                    indexed_revision=0,
                )
                db.add(stored)
                changed = True
            else:
                support_ids = list(stored.support_investigation_ids or [])
                if investigation_id not in support_ids:
                    support_ids.append(investigation_id)
                    stored.support_investigation_ids = support_ids
                    stored.support_count = len(support_ids)
                    changed = True
                verified_support_ids = list(
                    stored.verified_support_investigation_ids or []
                )
                if (
                    memory.verification in _VERIFIED_STATES
                    and investigation_id not in verified_support_ids
                ):
                    verified_support_ids.append(investigation_id)
                    stored.verified_support_investigation_ids = verified_support_ids
                    changed = True
                provenance = list(
                    dict.fromkeys(list(stored.provenance_ids or []) + list(memory.provenance_ids))
                )
                if provenance != list(stored.provenance_ids or []):
                    stored.provenance_ids = provenance
                    changed = True
                state_rank = {
                    "candidate": 0,
                    "provisional": 1,
                    "verified": 2,
                    "stable": 3,
                    "superseded": 4,
                }
                incoming_is_stronger = state_rank.get(
                    memory.verification, 0
                ) > state_rank.get(stored.verification, 0) or (
                    memory.verification == stored.verification
                    and memory.confidence > stored.confidence
                )
                if incoming_is_stronger:
                    stored.text = memory.text
                    stored.memory_type = memory.memory_type
                    stored.verification = memory.verification
                    stored.confidence = max(stored.confidence, memory.confidence)
                    stored.expires_at = (
                        None if memory.verification in {"verified", "stable"} else memory.expires_at
                    )
                    stored.tags = memory.tags
                    changed = True

            db.flush()
            self._record_support(
                db,
                stored,
                memory=memory,
                investigation_id=investigation_id,
            )
            self._record_conflicts(
                db,
                stored,
                memory=memory,
                investigation_id=investigation_id,
            )
            db.flush()
            has_pending_conflict = self._has_pending_conflict(db, stored.id)
            verified_support_count = len(
                stored.verified_support_investigation_ids or []
            )
            if (
                stored.verification in _VERIFIED_STATES
                and verified_support_count >= _STABLE_SUPPORT_THRESHOLD
                and stored.semantic_key
                and not has_pending_conflict
            ):
                if stored.verification != "stable" or stored.memory_type != "semantic_fact":
                    stored.verification = "stable"
                    stored.memory_type = "semantic_fact"
                    stored.confidence = max(stored.confidence, min(0.95, 0.7 + 0.08 * stored.support_count))
                    stored.expires_at = None
                    changed = True
            if changed and not is_new:
                stored.revision += 1

            if changed:
                self._enqueue_index(db, stored)
            db.flush()
            db.expunge(stored)
            return stored

    def correct(
        self,
        memory_id: str,
        replacement: IncidentMemory,
        *,
        investigation_id: str,
        actor_id: str,
    ) -> IncidentMemoryRecord:
        with self.store.session_factory.begin() as db:
            original = db.get(IncidentMemoryRecord, memory_id)
            if original is None:
                raise LookupError("Memory to correct was not found")
            if original.verification != "superseded":
                original.verification = "superseded"
                original.revision += 1
                original.expires_at = None
                self._enqueue_index(db, original)
        corrected = replace(
            replacement,
            supersedes_id=memory_id,
            tags={**replacement.tags, "corrected_by": actor_id},
        )
        return self.record(corrected, investigation_id=investigation_id)

    def search(
        self,
        query: str,
        *,
        tags: dict[str, str] | None = None,
        limit: int = 5,
        verification_states: frozenset[str] | None = None,
    ) -> list[MemorySearchResult]:
        if limit <= 0:
            return []
        raw_results = self.index.search(
            query,
            tags=tags,
            limit=max(limit * 4, 20),
        )
        if not raw_results:
            return []
        memory_ids = [item.memory.id for item in raw_results]
        with self.store.session_factory() as db:
            records = {
                record.id: record
                for record in db.scalars(
                    select(IncidentMemoryRecord).where(
                        IncidentMemoryRecord.id.in_(memory_ids)
                    )
                )
            }
            conflicts = list(
                db.scalars(
                    select(MemoryConflictRecord).where(
                        MemoryConflictRecord.status == "pending",
                        or_(
                            MemoryConflictRecord.memory_id.in_(memory_ids),
                            MemoryConflictRecord.conflicting_memory_id.in_(memory_ids),
                        ),
                    )
                )
            )
        quarantined_ids = {
            memory_id
            for conflict in conflicts
            for memory_id in (conflict.memory_id, conflict.conflicting_memory_id)
        }
        now = utc_now()
        filtered: list[MemorySearchResult] = []
        for result in raw_results:
            record = records.get(result.memory.id)
            if record is None or record.id in quarantined_ids:
                continue
            if record.verification == "superseded":
                continue
            if verification_states and record.verification not in verification_states:
                continue
            expires_at = record.expires_at
            if expires_at is not None and expires_at.tzinfo is None:
                expires_at = expires_at.replace(tzinfo=timezone.utc)
            if (
                record.verification in _CANDIDATE_STATES
                and expires_at is not None
                and expires_at <= now
            ):
                continue
            current = _record_to_memory(record)
            filtered.append(
                MemorySearchResult(
                    memory=current,
                    score=result.score,
                    lexical_rank=result.lexical_rank,
                    dense_rank=result.dense_rank,
                    verification_label=current.verification,
                )
            )
            if len(filtered) == limit:
                break
        return filtered

    def search_trusted(
        self,
        query: str,
        *,
        tags: dict[str, str] | None = None,
        limit: int = 5,
    ) -> list[MemorySearchResult]:
        return self.search(
            query,
            tags=tags,
            limit=limit,
            verification_states=_VERIFIED_STATES,
        )

    def search_trusted_many(
        self,
        queries: tuple[str, ...],
        *,
        tags: dict[str, str] | None = None,
        limit: int = 5,
    ) -> list[MemorySearchResult]:
        return self._search_many(
            queries,
            tags=tags,
            limit=limit,
            verification_states=_VERIFIED_STATES,
        )

    def search_candidates(
        self,
        query: str,
        *,
        tags: dict[str, str] | None = None,
        limit: int = 5,
    ) -> list[MemorySearchResult]:
        return self.search(
            query,
            tags=tags,
            limit=limit,
            verification_states=_CANDIDATE_STATES,
        )

    def search_candidates_many(
        self,
        queries: tuple[str, ...],
        *,
        tags: dict[str, str] | None = None,
        limit: int = 5,
    ) -> list[MemorySearchResult]:
        return self._search_many(
            queries,
            tags=tags,
            limit=limit,
            verification_states=_CANDIDATE_STATES,
        )

    def _search_many(
        self,
        queries: tuple[str, ...],
        *,
        tags: dict[str, str] | None,
        limit: int,
        verification_states: frozenset[str],
    ) -> list[MemorySearchResult]:
        unique_queries = tuple(
            dict.fromkeys(query.strip() for query in queries if query.strip())
        )
        if not unique_queries or limit <= 0:
            return []
        fused_scores: dict[str, float] = {}
        best_results: dict[str, MemorySearchResult] = {}
        per_query_limit = max(limit * 3, 10)
        for query_index, query in enumerate(unique_queries, start=1):
            query_weight = 1 / query_index
            results = self.search(
                query,
                tags=tags,
                limit=per_query_limit,
                verification_states=verification_states,
            )
            for rank, result in enumerate(results, start=1):
                memory_id = result.memory.id
                fused_scores[memory_id] = fused_scores.get(
                    memory_id, 0.0
                ) + query_weight / (60 + rank)
                previous = best_results.get(memory_id)
                if previous is None or result.score > previous.score:
                    best_results[memory_id] = result
        ranked_ids = sorted(
            fused_scores,
            key=lambda memory_id: (
                fused_scores[memory_id],
                best_results[memory_id].score,
            ),
            reverse=True,
        )[:limit]
        return [
            MemorySearchResult(
                memory=best_results[memory_id].memory,
                score=fused_scores[memory_id],
                lexical_rank=best_results[memory_id].lexical_rank,
                dense_rank=best_results[memory_id].dense_rank,
                verification_label=best_results[memory_id].verification_label,
            )
            for memory_id in ranked_ids
        ]

    def index_memory(self, memory_id: str, *, revision: int) -> None:
        with self.store.session_factory() as db:
            record = db.get(IncidentMemoryRecord, memory_id)
            if record is None:
                return
            if record.indexed_revision >= revision:
                return
            memory = _record_to_memory(record)
            current_revision = record.revision
        self.index.upsert(memory)
        with self.store.session_factory.begin() as db:
            record = db.get(IncidentMemoryRecord, memory_id)
            if record is not None and record.indexed_revision < current_revision:
                record.indexed_revision = current_revision
                record.indexed_at = utc_now()

    def rebuild_index(self) -> int:
        with self.store.session_factory() as db:
            records = list(db.scalars(select(IncidentMemoryRecord)))
        memories = [_record_to_memory(record) for record in records]
        self.index.rebuild(memories)
        with self.store.session_factory.begin() as db:
            for record in db.scalars(select(IncidentMemoryRecord)):
                record.indexed_revision = record.revision
                record.indexed_at = utc_now()
        return len(memories)

    @staticmethod
    def _enqueue_index(db, memory: IncidentMemoryRecord) -> None:
        event_hash = sha256(f"{memory.id}:{memory.revision}".encode("utf-8")).hexdigest()[:32]
        event_id = f"outbox_memory_{event_hash}"
        if db.get(OutboxEventRecord, event_id) is None:
            db.add(
                OutboxEventRecord(
                    id=event_id,
                    aggregate_id=memory.investigation_id,
                    event_type="memory.index_requested",
                    payload={"memory_id": memory.id, "revision": memory.revision},
                )
            )

    @staticmethod
    def _record_support(
        db,
        stored: IncidentMemoryRecord,
        *,
        memory: IncidentMemory,
        investigation_id: str,
    ) -> None:
        support_id = sha256(
            f"{stored.id}:{investigation_id}".encode("utf-8")
        ).hexdigest()[:32]
        support = db.get(MemorySupportRecord, f"memory_support_{support_id}")
        if support is None:
            db.add(
                MemorySupportRecord(
                    id=f"memory_support_{support_id}",
                    memory_id=stored.id,
                    investigation_id=investigation_id,
                    verification=memory.verification,
                    subject=str(memory.tags.get("subject", "")),
                    predicate=str(memory.tags.get("predicate", "")),
                    value=str(memory.tags.get("value", "")),
                    provenance_ids=list(memory.provenance_ids),
                )
            )
            return
        state_rank = {"candidate": 0, "provisional": 1, "verified": 2, "stable": 3}
        if state_rank.get(memory.verification, 0) > state_rank.get(
            support.verification, 0
        ):
            support.verification = memory.verification
        support.provenance_ids = list(
            dict.fromkeys([*support.provenance_ids, *memory.provenance_ids])
        )

    @staticmethod
    def _record_conflicts(
        db,
        stored: IncidentMemoryRecord,
        *,
        memory: IncidentMemory,
        investigation_id: str,
    ) -> None:
        if memory.verification not in _VERIFIED_STATES:
            return
        subject = memory.tags.get("subject")
        predicate = memory.tags.get("predicate")
        value = memory.tags.get("value")
        if not subject or not predicate:
            return
        candidates = list(
            db.scalars(
                select(MemorySupportRecord).where(
                    MemorySupportRecord.memory_id != stored.id,
                    MemorySupportRecord.investigation_id == investigation_id,
                    MemorySupportRecord.verification.in_(("verified", "stable")),
                    MemorySupportRecord.subject == subject,
                    MemorySupportRecord.predicate == predicate,
                    MemorySupportRecord.value != value,
                )
            )
        )
        for other in candidates:
            left, right = sorted((stored.id, other.memory_id))
            exists = db.scalar(
                select(MemoryConflictRecord.id).where(
                    MemoryConflictRecord.memory_id == left,
                    MemoryConflictRecord.conflicting_memory_id == right,
                )
            )
            if exists is None:
                db.add(
                    MemoryConflictRecord(
                        id=f"memory_conflict_{uuid4().hex[:20]}",
                        memory_id=left,
                        conflicting_memory_id=right,
                    )
                )

    @staticmethod
    def _has_pending_conflict(db, memory_id: str) -> bool:
        return (
            db.scalar(
                select(MemoryConflictRecord.id).where(
                    MemoryConflictRecord.status == "pending",
                    or_(
                        MemoryConflictRecord.memory_id == memory_id,
                        MemoryConflictRecord.conflicting_memory_id == memory_id,
                    ),
                )
            )
            is not None
        )

    def settle_investigation(
        self,
        result: InvestigationResult,
        *,
        investigation_id: str,
        experiment_id: str,
    ) -> None:
        for evidence in result.evidence:
            payload_text = json.dumps(evidence.payload, ensure_ascii=False, sort_keys=True)
            value = sha256(payload_text.encode("utf-8")).hexdigest()[:16]
            memory = self.lifecycle.from_observation(
                text=f"Experiment {experiment_id}: {evidence.summary} Evidence: {payload_text}",
                evidence_type=evidence.evidence_type,
                confidence=(
                    0.9
                    if evidence.evidence_type
                    in {"metric", "allocation", "release", "business_event", "segment"}
                    else 0.6
                ),
                provenance_ids=(f"{investigation_id}_{evidence.id}",),
                tags={
                    "product": "forensics",
                    "experiment_id": experiment_id,
                    "evidence_type": evidence.evidence_type,
                    "subject": f"experiment:{experiment_id}",
                    "predicate": f"observation:{evidence.evidence_type}",
                    "value": value,
                    "semantic_key": f"observation:{evidence.evidence_type}:{value}",
                },
            )
            self.record(memory, investigation_id=investigation_id)
        self.settle_diagnosis(
            investigation_id=investigation_id,
            experiment_id=experiment_id,
            root_cause=result.root_cause,
            confidence=result.confidence,
            evidence_types={item.evidence_type for item in result.evidence},
            provenance_ids=tuple(f"{investigation_id}_{item.id}" for item in result.evidence),
            recovery_verified=False,
            evidence_context=self._evidence_context(
                (
                    item.evidence_type,
                    item.summary,
                    item.payload,
                )
                for item in result.evidence
            ),
        )

    def settle_diagnosis(
        self,
        *,
        investigation_id: str,
        experiment_id: str,
        root_cause: str,
        confidence: float,
        evidence_types: set[str],
        provenance_ids: tuple[str, ...],
        recovery_verified: bool,
        evidence_context: str = "",
    ) -> IncidentMemoryRecord:
        tags = diagnosis_memory_tags(
            experiment_id=experiment_id,
            root_cause=root_cause,
        )
        memory = self.lifecycle.from_diagnosis(
            text=(
                f"Forensics checkout conversion investigation {investigation_id} "
                f"diagnosed root cause {root_cause}. "
                f"Observed incident context: {evidence_context}"
            ),
            confidence=confidence,
            evidence_types=evidence_types,
            provenance_ids=provenance_ids,
            recovery_verified=recovery_verified,
            tags=tags,
        )
        return self.record(memory, investigation_id=investigation_id)

    def settle_persisted_detail(self, detail: dict, *, experiment_id: str) -> None:
        investigation_id = str(detail["id"])
        for evidence in detail.get("evidence", []):
            if evidence.get("evidence_type") == "recovery":
                continue
            evidence_type = str(evidence["evidence_type"])
            payload_text = json.dumps(evidence.get("payload", {}), ensure_ascii=False, sort_keys=True)
            value = sha256(payload_text.encode("utf-8")).hexdigest()[:16]
            memory = self.lifecycle.from_observation(
                text=f"Experiment {experiment_id}: {evidence['summary']} Evidence: {payload_text}",
                evidence_type=evidence_type,
                confidence=(
                    0.9
                    if evidence_type
                    in {"metric", "allocation", "release", "business_event", "segment"}
                    else 0.6
                ),
                provenance_ids=(str(evidence["id"]),),
                tags={
                    "product": "forensics",
                    "experiment_id": experiment_id,
                    "evidence_type": evidence_type,
                    "subject": f"experiment:{experiment_id}",
                    "predicate": f"observation:{evidence_type}",
                    "value": value,
                    "semantic_key": f"observation:{evidence_type}:{value}",
                },
            )
            self.record(memory, investigation_id=investigation_id)
        evidence_types = {str(item["evidence_type"]) for item in detail.get("evidence", [])}
        self.settle_diagnosis(
            investigation_id=investigation_id,
            experiment_id=experiment_id,
            root_cause=str(detail.get("root_cause", "needs_human_analysis")),
            confidence=float(detail.get("confidence", 0.0)),
            evidence_types=evidence_types,
            provenance_ids=tuple(str(item["id"]) for item in detail.get("evidence", [])),
            recovery_verified=bool(detail.get("recovery_verified", False)),
            evidence_context=self._evidence_context(
                (
                    str(item["evidence_type"]),
                    str(item.get("summary", "")),
                    dict(item.get("payload", {})),
                )
                for item in detail.get("evidence", [])
            ),
        )

    @staticmethod
    def _evidence_context(
        evidence_rows: Iterable[tuple[str, str, dict[str, Any]]],
    ) -> str:
        parts = []
        for evidence_type, summary, payload in evidence_rows:
            payload_text = json.dumps(payload, ensure_ascii=False, sort_keys=True)
            parts.append(f"{evidence_type}: {summary} {payload_text}")
        return " | ".join(parts)[:2_400]
