from __future__ import annotations

from datetime import timezone
from hashlib import sha256
import json
from uuid import uuid4

from sqlalchemy import select

from app.experiment_store import ExperimentStore, IncidentMemoryRecord, MemoryConflictRecord
from app.incident_memory import IncidentMemory, IncidentMemoryIndex, MemoryLifecycle, MemorySearchResult
from app.investigation_agent import InvestigationResult
from app.knowledge_retrieval import deterministic_dense_encoder, overlap_reranker


def _normalized(text: str) -> str:
    return " ".join(text.lower().split())


def _fingerprint(text: str) -> str:
    return sha256(_normalized(text).encode("utf-8")).hexdigest()


class PersistentIncidentMemoryRepository:
    def __init__(self, store: ExperimentStore, lifecycle: MemoryLifecycle | None = None):
        self.store = store
        self.lifecycle = lifecycle or MemoryLifecycle()

    def record(self, memory: IncidentMemory, *, investigation_id: str) -> IncidentMemoryRecord:
        fingerprint = _fingerprint(memory.text)
        with self.store.session_factory.begin() as db:
            stored = db.scalar(
                select(IncidentMemoryRecord).where(IncidentMemoryRecord.fingerprint == fingerprint)
            )
            if stored is None:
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
                )
                db.add(stored)
                db.flush()
            else:
                stored.provenance_ids = list(
                    dict.fromkeys(list(stored.provenance_ids or []) + list(memory.provenance_ids))
                )
                if memory.verification == "verified" or memory.confidence > stored.confidence:
                    stored.memory_type = memory.memory_type
                    stored.verification = memory.verification
                    stored.confidence = max(stored.confidence, memory.confidence)
                    stored.expires_at = None if memory.verification == "verified" else memory.expires_at
                    stored.tags = memory.tags

            if stored.verification == "verified":
                subject = stored.tags.get("subject")
                predicate = stored.tags.get("predicate")
                value = stored.tags.get("value")
                if subject and predicate:
                    conflicts = list(
                        db.scalars(
                            select(IncidentMemoryRecord).where(
                                IncidentMemoryRecord.id != stored.id,
                                IncidentMemoryRecord.verification == "verified",
                            )
                        )
                    )
                    for other in conflicts:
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
            db.flush()
            db.expunge(stored)
            return stored

    def search(
        self,
        query: str,
        *,
        tags: dict[str, str] | None = None,
        limit: int = 5,
    ) -> list[MemorySearchResult]:
        index = IncidentMemoryIndex(
            dense_encoder=deterministic_dense_encoder,
            reranker=lambda prompt, memories: overlap_reranker(prompt, [item.text for item in memories]),
        )
        with self.store.session_factory() as db:
            records = list(db.scalars(select(IncidentMemoryRecord)))
        for record in records:
            created_at = record.created_at
            expires_at = record.expires_at
            if created_at.tzinfo is None:
                created_at = created_at.replace(tzinfo=timezone.utc)
            if expires_at is not None and expires_at.tzinfo is None:
                expires_at = expires_at.replace(tzinfo=timezone.utc)
            index.add(
                IncidentMemory(
                    id=record.id,
                    text=record.text,
                    memory_type=record.memory_type,
                    verification=record.verification,
                    confidence=record.confidence,
                    provenance_ids=tuple(record.provenance_ids or []),
                    tags=dict(record.tags or {}),
                    created_at=created_at,
                    expires_at=expires_at,
                )
            )
        return index.search(query, tags=tags, limit=limit)

    def settle_investigation(
        self,
        result: InvestigationResult,
        *,
        investigation_id: str,
        experiment_id: str,
    ) -> None:
        for evidence in result.evidence:
            objective = evidence.evidence_type in {"metric", "allocation", "release", "business_event", "segment"}
            payload_text = json.dumps(evidence.payload, ensure_ascii=False, sort_keys=True)
            memory = self.lifecycle.from_observation(
                text=f"Experiment {experiment_id}: {evidence.summary} Evidence: {payload_text}",
                evidence_type=evidence.evidence_type,
                confidence=0.9 if objective else 0.6,
                provenance_ids=(f"{investigation_id}_{evidence.id}",),
                tags={
                    "product": "experimentops",
                    "experiment_id": experiment_id,
                    "evidence_type": evidence.evidence_type,
                    "subject": f"{investigation_id}:{evidence.id}",
                    "predicate": "observation",
                    "value": sha256(payload_text.encode("utf-8")).hexdigest()[:16],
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
                "subject": investigation_id,
                "predicate": "root_cause",
                "value": root_cause,
            },
        )
        return self.record(memory, investigation_id=investigation_id)

    def settle_persisted_detail(self, detail: dict, *, experiment_id: str) -> None:
        investigation_id = str(detail["id"])
        for evidence in detail.get("evidence", []):
            if evidence.get("evidence_type") == "recovery":
                continue
            evidence_type = str(evidence["evidence_type"])
            objective = evidence_type in {"metric", "allocation", "release", "business_event", "segment"}
            payload_text = json.dumps(evidence.get("payload", {}), ensure_ascii=False, sort_keys=True)
            memory = self.lifecycle.from_observation(
                text=f"Experiment {experiment_id}: {evidence['summary']} Evidence: {payload_text}",
                evidence_type=evidence_type,
                confidence=0.9 if objective else 0.6,
                provenance_ids=(str(evidence["id"]),),
                tags={
                    "product": "experimentops",
                    "experiment_id": experiment_id,
                    "evidence_type": evidence_type,
                    "subject": f"{investigation_id}:{evidence['id']}",
                    "predicate": "observation",
                    "value": sha256(payload_text.encode("utf-8")).hexdigest()[:16],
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
