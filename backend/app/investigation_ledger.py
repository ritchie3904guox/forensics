from __future__ import annotations

import json
from enum import StrEnum
from typing import Any, Iterable
from uuid import uuid4

from sqlalchemy import func, select, update

from app.experiment_store import (
    ContextSnapshotRecord,
    EvidenceRecord,
    ExperimentStore,
    HypothesisRecord,
    InvestigationRecord,
    ModelDecisionRecord,
)


class InvestigationLifecycle(StrEnum):
    PENDING = "pending"
    RUNNING = "running"
    AWAITING_APPROVAL = "awaiting_approval"
    VERIFYING = "verifying"
    NEEDS_HUMAN = "needs_human"
    COMPLETED = "completed"
    FAILED = "failed"


class InvestigationReasoningPhase(StrEnum):
    PREFLIGHT = "preflight"
    ADAPTIVE_INVESTIGATION = "adaptive_investigation"
    SYNTHESIS = "synthesis"
    RESOLUTION = "resolution"


class HypothesisStatus(StrEnum):
    ACTIVE = "active"
    SUPPORTED = "supported"
    REJECTED = "rejected"
    CONFLICTED = "conflicted"


class InvalidInvestigationTransitionError(ValueError):
    pass


class OptimisticLockError(RuntimeError):
    pass


class InvalidEvidenceReferenceError(ValueError):
    pass


_ALLOWED_TRANSITIONS: dict[InvestigationLifecycle, set[InvestigationLifecycle]] = {
    InvestigationLifecycle.PENDING: {InvestigationLifecycle.RUNNING, InvestigationLifecycle.FAILED},
    InvestigationLifecycle.RUNNING: {
        InvestigationLifecycle.AWAITING_APPROVAL,
        InvestigationLifecycle.VERIFYING,
        InvestigationLifecycle.NEEDS_HUMAN,
        InvestigationLifecycle.COMPLETED,
        InvestigationLifecycle.FAILED,
    },
    InvestigationLifecycle.AWAITING_APPROVAL: {
        InvestigationLifecycle.VERIFYING,
        InvestigationLifecycle.NEEDS_HUMAN,
        InvestigationLifecycle.COMPLETED,
        InvestigationLifecycle.FAILED,
    },
    InvestigationLifecycle.VERIFYING: {
        InvestigationLifecycle.COMPLETED,
        InvestigationLifecycle.NEEDS_HUMAN,
        InvestigationLifecycle.FAILED,
    },
    InvestigationLifecycle.NEEDS_HUMAN: {InvestigationLifecycle.RUNNING, InvestigationLifecycle.FAILED},
    InvestigationLifecycle.COMPLETED: set(),
    InvestigationLifecycle.FAILED: set(),
}


class InvestigationLedger:
    """Persistence boundary for the governed investigation state and audit ledger.

    This deliberately records state and facts only. Planner, tool resolution, and
    orchestration are introduced in later steps.
    """

    def __init__(self, store: ExperimentStore):
        self.store = store

    def transition(
        self,
        investigation_id: str,
        *,
        to_status: InvestigationLifecycle,
        expected_version: int,
        reasoning_phase: InvestigationReasoningPhase | None = None,
    ) -> InvestigationRecord:
        with self.store.session_factory.begin() as db:
            current = db.get(InvestigationRecord, investigation_id)
            if current is None:
                raise LookupError("Investigation not found")
            current_status = InvestigationLifecycle(current.status)
            if to_status not in _ALLOWED_TRANSITIONS[current_status]:
                raise InvalidInvestigationTransitionError(
                    f"Cannot transition investigation from {current_status} to {to_status}"
                )
            values: dict[str, Any] = {
                "status": to_status.value,
                "version": expected_version + 1,
            }
            if reasoning_phase is not None:
                values["reasoning_phase"] = reasoning_phase.value
            result = db.execute(
                update(InvestigationRecord)
                .where(
                    InvestigationRecord.id == investigation_id,
                    InvestigationRecord.version == expected_version,
                )
                .values(**values)
            )
            if result.rowcount != 1:
                raise OptimisticLockError(
                    f"Investigation version changed; expected {expected_version}"
                )
            db.expire(current)
            updated = db.get(InvestigationRecord, investigation_id)
            assert updated is not None
            return updated

    def append_hypothesis(
        self,
        investigation_id: str,
        *,
        code: str,
        statement: str,
        confidence: float,
        status: HypothesisStatus = HypothesisStatus.ACTIVE,
        source_decision_id: str | None = None,
    ) -> HypothesisRecord:
        self._require_investigation(investigation_id)
        with self.store.session_factory.begin() as db:
            record = HypothesisRecord(
                id=f"hyp_{uuid4().hex[:20]}",
                investigation_id=investigation_id,
                code=code,
                statement=statement,
                status=status.value,
                confidence=confidence,
                source_decision_id=source_decision_id,
            )
            db.add(record)
            db.flush()
            return record

    def append_evidence(
        self,
        investigation_id: str,
        *,
        evidence_type: str,
        source_type: str,
        action_name: str,
        action_arguments: dict[str, Any],
        observation: str,
        summary: str,
        payload: dict[str, Any],
    ) -> EvidenceRecord:
        self._require_investigation(investigation_id)
        with self.store.session_factory.begin() as db:
            record = EvidenceRecord(
                id=f"ev_{uuid4().hex[:20]}",
                investigation_id=investigation_id,
                evidence_type=evidence_type,
                source_type=source_type,
                action_name=action_name,
                action_arguments=action_arguments,
                observation=observation,
                summary=summary,
                payload=payload,
            )
            db.add(record)
            db.flush()
            return record

    def append_model_decision(
        self,
        investigation_id: str,
        *,
        decision_type: str,
        current_focus: str,
        reason_summary: str,
        supporting_evidence_ids: Iterable[str],
        conflicting_evidence_ids: Iterable[str],
        tool_name: str = "",
        tool_arguments: dict[str, Any] | None = None,
        expected_signal: str = "",
    ) -> ModelDecisionRecord:
        supporting_ids = list(supporting_evidence_ids)
        conflicting_ids = list(conflicting_evidence_ids)
        self._validate_evidence_references(investigation_id, [*supporting_ids, *conflicting_ids])
        with self.store.session_factory.begin() as db:
            record = ModelDecisionRecord(
                id=f"decision_{uuid4().hex[:20]}",
                investigation_id=investigation_id,
                decision_type=decision_type,
                current_focus=current_focus,
                reason_summary=reason_summary,
                tool_name=tool_name,
                tool_arguments=tool_arguments or {},
                expected_signal=expected_signal,
                supporting_evidence_ids=supporting_ids,
                conflicting_evidence_ids=conflicting_ids,
            )
            db.add(record)
            db.flush()
            return record

    def create_context_snapshot(
        self,
        investigation_id: str,
        *,
        payload: dict[str, Any],
        decision_id: str | None = None,
    ) -> ContextSnapshotRecord:
        self._require_investigation(investigation_id)
        normalized_payload = json.loads(json.dumps(payload, ensure_ascii=False))
        with self.store.session_factory.begin() as db:
            latest = db.scalar(
                select(func.max(ContextSnapshotRecord.sequence)).where(
                    ContextSnapshotRecord.investigation_id == investigation_id
                )
            )
            record = ContextSnapshotRecord(
                id=f"ctx_{uuid4().hex[:20]}",
                investigation_id=investigation_id,
                decision_id=decision_id,
                sequence=(latest or 0) + 1,
                payload=normalized_payload,
            )
            db.add(record)
            db.flush()
            return record

    def _require_investigation(self, investigation_id: str) -> None:
        with self.store.session_factory() as db:
            if db.get(InvestigationRecord, investigation_id) is None:
                raise LookupError("Investigation not found")

    def _validate_evidence_references(self, investigation_id: str, evidence_ids: list[str]) -> None:
        if not evidence_ids:
            return
        if len(evidence_ids) != len(set(evidence_ids)):
            raise InvalidEvidenceReferenceError("Evidence references must not repeat")
        with self.store.session_factory() as db:
            found_ids = set(
                db.scalars(
                    select(EvidenceRecord.id).where(
                        EvidenceRecord.investigation_id == investigation_id,
                        EvidenceRecord.id.in_(evidence_ids),
                    )
                )
            )
        missing_ids = sorted(set(evidence_ids) - found_ids)
        if missing_ids:
            raise InvalidEvidenceReferenceError(
                f"Evidence references are missing or belong to another investigation: {', '.join(missing_ids)}"
            )
