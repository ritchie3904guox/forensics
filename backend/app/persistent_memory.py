from __future__ import annotations

from dataclasses import replace
from datetime import timezone
from hashlib import sha256
import json
from uuid import uuid4

from sqlalchemy import select

from app.experiment_store import (
    ExperimentStore,
    IncidentMemoryRecord,
    MemoryConflictRecord,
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


def _normalized(text: str) -> str:
    return " ".join(text.lower().split())


def _semantic_key(memory: IncidentMemory) -> str:
    return memory.semantic_key or str(memory.tags.get("semantic_key", ""))


def _fingerprint(memory: IncidentMemory) -> str:
    semantic_key = _semantic_key(memory)
    identity = (
        f"correction:{memory.supersedes_id}:{memory.id}"
        if memory.supersedes_id
        else f"semantic:{semantic_key}" if semantic_key else f"text:{_normalized(memory.text)}"
    )
    return sha256(identity.encode("utf-8")).hexdigest()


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
                provenance = list(
                    dict.fromkeys(list(stored.provenance_ids or []) + list(memory.provenance_ids))
                )
                if provenance != list(stored.provenance_ids or []):
                    stored.provenance_ids = provenance
                    changed = True
                incoming_is_stronger = (
                    memory.verification in {"verified", "stable"}
                    and stored.verification not in {"verified", "stable"}
                ) or memory.confidence > stored.confidence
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

            if stored.support_count >= _STABLE_SUPPORT_THRESHOLD and stored.semantic_key:
                if stored.verification != "stable" or stored.memory_type != "semantic_fact":
                    stored.verification = "stable"
                    stored.memory_type = "semantic_fact"
                    stored.confidence = max(stored.confidence, min(0.95, 0.7 + 0.08 * stored.support_count))
                    stored.expires_at = None
                    changed = True
            if changed and not is_new:
                stored.revision += 1

            db.flush()
            if changed:
                self._enqueue_index(db, stored)
            self._record_conflicts(db, stored)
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
    ) -> list[MemorySearchResult]:
        return self.index.search(query, tags=tags, limit=limit)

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
    def _record_conflicts(db, stored: IncidentMemoryRecord) -> None:
        if stored.verification not in {"verified", "stable"}:
            return
        subject = stored.tags.get("subject")
        predicate = stored.tags.get("predicate")
        value = stored.tags.get("value")
        if not subject or not predicate:
            return
        candidates = list(
            db.scalars(
                select(IncidentMemoryRecord).where(
                    IncidentMemoryRecord.id != stored.id,
                    IncidentMemoryRecord.verification.in_(("verified", "stable")),
                )
            )
        )
        for other in candidates:
            if (
                other.tags.get("subject") == subject
                and other.tags.get("predicate") == predicate
                and other.tags.get("value") != value
            ):
                left, right = sorted((stored.id, other.id))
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
                confidence=0.9 if evidence.evidence_type in {"metric", "allocation", "release", "business_event", "segment"} else 0.6,
                provenance_ids=(f"{investigation_id}_{evidence.id}",),
                tags={
                    "product": "experimentops",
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
    ) -> IncidentMemoryRecord:
        semantic_key = f"root_cause:{root_cause}"
        memory = self.lifecycle.from_diagnosis(
            text=(
                f"ExperimentOps checkout conversion investigation {investigation_id} "
                f"diagnosed root cause {root_cause}."
            ),
            confidence=confidence,
            evidence_types=evidence_types,
            provenance_ids=provenance_ids,
            recovery_verified=recovery_verified,
            tags={
                "product": "experimentops",
                "experiment_id": experiment_id,
                "subject": "checkout_payment",
                "predicate": "root_cause",
                "value": root_cause,
                "semantic_key": semantic_key,
            },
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
                confidence=0.9 if evidence_type in {"metric", "allocation", "release", "business_event", "segment"} else 0.6,
                provenance_ids=(str(evidence["id"]),),
                tags={
                    "product": "experimentops",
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
        )
