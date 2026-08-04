from __future__ import annotations

from uuid import uuid4

from sqlalchemy import select

from app.action_executor import SyntheticActionExecutor
from app.experiment_domain import ScenarioType
from app.experiment_store import (
    ActionExecutionRecord,
    ApprovalRequestRecord,
    EvidenceRecord,
    ExperimentStore,
    IdempotencyRecord,
    InvestigationRecord,
    InvestigationStepRecord,
)
from app.investigation_agent import InvestigationAgent
from app.simulator import generate_scenario


class ApprovalConflictError(RuntimeError):
    pass


class InvestigationVersionConflictError(RuntimeError):
    pass


class InvestigationService:
    """Application boundary for deterministic diagnosis and guarded actions."""

    def __init__(self, store: ExperimentStore, action_executor: SyntheticActionExecutor | None = None):
        self.store = store
        self.action_executor = action_executor or SyntheticActionExecutor()

    def run_if_needed(self, investigation_id: str) -> dict:
        if self.store.has_investigation_steps(investigation_id):
            detail = self.store.investigation_detail(investigation_id)
            assert detail is not None
            return detail

        experiment_id, seed, split, root_cause = self.store.scenario_identity_for_investigation(investigation_id)
        scenario = generate_scenario(ScenarioType(root_cause), seed=seed, split=split)
        if scenario.id != experiment_id:
            raise RuntimeError("Synthetic scenario identity mismatch")
        result = InvestigationAgent().run(scenario)

        with self.store.session_factory.begin() as db:
            investigation = db.get(InvestigationRecord, investigation_id)
            if investigation is None:
                raise LookupError("Investigation not found")
            already_persisted = db.scalar(
                select(InvestigationStepRecord.id).where(
                    InvestigationStepRecord.investigation_id == investigation_id
                )
            )
            if already_persisted is None:
                evidence_ids: dict[str, str] = {}
                for item in result.evidence:
                    stored_id = f"{investigation_id}_{item.id}"
                    evidence_ids[item.id] = stored_id
                    db.add(
                        EvidenceRecord(
                            id=stored_id,
                            investigation_id=investigation_id,
                            evidence_type=item.evidence_type,
                            summary=item.summary,
                            payload=item.payload,
                        )
                    )
                for step in result.steps:
                    db.add(
                        InvestigationStepRecord(
                            id=f"{investigation_id}_step_{step.sequence}",
                            investigation_id=investigation_id,
                            sequence=step.sequence,
                            phase=step.phase.value,
                            action=step.action,
                            arguments=step.arguments,
                            observation=step.observation,
                            evidence_id=evidence_ids[step.evidence_id],
                            cost=step.cost,
                            budget_remaining=step.budget_remaining,
                            batch_id=step.batch_id,
                        )
                    )
                investigation.status = result.status
                investigation.root_cause = result.root_cause
                investigation.confidence = result.confidence
                investigation.summary = result.summary
                investigation.proposed_action = result.proposed_action
                investigation.budget_remaining = result.budget_remaining
                investigation.version += 1
                if result.status == "awaiting_approval":
                    db.add(
                        ApprovalRequestRecord(
                            id=f"approval_{uuid4().hex[:20]}",
                            investigation_id=investigation_id,
                            action=result.proposed_action,
                            requested_by=investigation.created_by,
                        )
                    )

        detail = self.store.investigation_detail(investigation_id)
        assert detail is not None
        return detail

    def decide_approval(
        self,
        *,
        approval_id: str,
        actor_id: str,
        decision: str,
        comment: str,
        expected_version: int,
        idempotency_key: str,
    ) -> dict:
        operation = f"approval:{approval_id}:{decision}"
        with self.store.session_factory.begin() as db:
            existing = db.scalar(
                select(IdempotencyRecord).where(
                    IdempotencyRecord.actor_id == actor_id,
                    IdempotencyRecord.idempotency_key == idempotency_key,
                    IdempotencyRecord.operation == operation,
                )
            )
            if existing is not None:
                investigation_id = existing.resource_id
            else:
                approval = db.get(ApprovalRequestRecord, approval_id)
                if approval is None:
                    raise LookupError("Approval not found")
                if approval.status != "pending":
                    raise ApprovalConflictError("Approval has already been decided")
                investigation = db.get(InvestigationRecord, approval.investigation_id)
                if investigation is None:
                    raise LookupError("Investigation not found")
                if investigation.version != expected_version:
                    raise InvestigationVersionConflictError(
                        f"Investigation version is {investigation.version}, expected {expected_version}"
                    )
                investigation_id = investigation.id
                approval.decided_by = actor_id
                approval.comment = comment
                if decision == "rejected":
                    approval.status = "rejected"
                    investigation.status = "completed"
                    investigation.summary = f"{investigation.summary} Proposed action was rejected by an approver."
                    investigation.version += 1
                else:
                    approval.status = "approved"
                    investigation.status = "verifying"
                    execution = self.action_executor.execute(approval.action, investigation.id)
                    verification = self.action_executor.verify_recovery(investigation.id, execution)
                    db.add(
                        ActionExecutionRecord(
                            id=f"execution_{uuid4().hex[:20]}",
                            approval_id=approval.id,
                            investigation_id=investigation.id,
                            action=approval.action,
                            result={
                                "gateway": execution.gateway,
                                "outcome": "executed" if execution.executed else "failed",
                                "online_impact": execution.online_impact,
                            },
                        )
                    )
                    recovery_id = f"{investigation.id}_recovery"
                    db.add(
                        EvidenceRecord(
                            id=recovery_id,
                            investigation_id=investigation.id,
                            evidence_type="recovery",
                            summary="Synthetic post-action metrics returned to the expected range.",
                            payload={"recovered": verification.recovered, "source": verification.source},
                        )
                    )
                    approval.status = "executed"
                    investigation.action_executed = True
                    investigation.recovery_verified = verification.recovered
                    investigation.status = "completed"
                    investigation.summary = f"{investigation.summary} Recovery was verified after approved simulation."
                    investigation.version += 2
                db.add(
                    IdempotencyRecord(
                        id=f"idem_{uuid4().hex[:20]}",
                        actor_id=actor_id,
                        idempotency_key=idempotency_key,
                        operation=operation,
                        resource_id=investigation_id,
                    )
                )

        detail = self.store.investigation_detail(investigation_id)
        assert detail is not None
        return detail
