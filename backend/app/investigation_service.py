from __future__ import annotations

from typing import Callable
from uuid import uuid4

from sqlalchemy import select

from app.action_executor import SyntheticActionExecutor
from app.adaptive_orchestrator import InvestigationRuntimeCheckpoint
from app.experiment_store import (
    ActionExecutionRecord,
    ApprovalRequestRecord,
    ContextSnapshotRecord,
    EvidenceRecord,
    ExperimentStore,
    HypothesisRecord,
    IdempotencyRecord,
    InvestigationCheckpointRecord,
    InvestigationEventRecord,
    InvestigationRecord,
    InvestigationStepRecord,
    ModelDecisionRecord,
    OutboxEventRecord,
)
from app.investigation_agent import InvestigationAgent
from app.incident_memory import IncidentMemory, utc_now as memory_utc_now
from app.persistent_memory import (
    PersistentIncidentMemoryRepository,
    build_memory_queries,
    diagnosis_memory_tags,
)
from app.policy_runtime import InvestigationPolicyRouter


class ApprovalConflictError(RuntimeError):
    pass


class InvestigationVersionConflictError(RuntimeError):
    pass


class InvestigationService:
    """Application boundary for deterministic diagnosis and guarded actions."""

    def __init__(
        self,
        store: ExperimentStore,
        action_executor: SyntheticActionExecutor | None = None,
        memory_repository: PersistentIncidentMemoryRepository | None = None,
        policy_router: InvestigationPolicyRouter | None = None,
        checkpoint_observer: Callable[[InvestigationRuntimeCheckpoint], None] | None = None,
    ):
        self.store = store
        self.action_executor = action_executor or SyntheticActionExecutor(store)
        self.memory_repository = memory_repository or PersistentIncidentMemoryRepository(store)
        self.policy_router = policy_router or InvestigationPolicyRouter()
        self.checkpoint_observer = checkpoint_observer

    def run_if_needed(self, investigation_id: str) -> dict:
        if self.store.has_investigation_steps(investigation_id):
            detail = self.store.investigation_detail(investigation_id)
            assert detail is not None
            experiment_id = self.store.experiment_id_for_investigation(investigation_id)
            self.memory_repository.settle_persisted_detail(detail, experiment_id=experiment_id)
            return detail

        with self.store.session_factory.begin() as db:
            investigation = db.get(InvestigationRecord, investigation_id)
            if investigation is None:
                raise LookupError("Investigation not found")
            started = db.scalar(
                select(InvestigationEventRecord.id).where(
                    InvestigationEventRecord.event_key == f"{investigation_id}:started"
                )
            )
            if started is None:
                investigation.status = "running"
                investigation.reasoning_phase = "preflight"
                investigation.version += 1
                db.add(
                    InvestigationEventRecord(
                        event_key=f"{investigation_id}:started",
                        investigation_id=investigation_id,
                        event_type="investigation.started",
                        payload={
                            "policy_requested": investigation.policy,
                            "status": "running",
                            "reasoning_phase": "preflight",
                            "budget": investigation.budget_remaining,
                        },
                    )
                )

        experiment_id = self.store.experiment_id_for_investigation(investigation_id)
        experiment_data = self.store.experiment_data_for_investigation(investigation_id)
        memory_queries = build_memory_queries(experiment_data)
        trusted_memories = self.memory_repository.search_trusted_many(
            memory_queries,
            tags={
                "product": "forensics",
                "memory_scope": "checkout_conversion:v1",
            },
            limit=2,
        )
        candidate_memories = self.memory_repository.search_candidates_many(
            memory_queries,
            tags={"product": "forensics"},
            limit=1,
        )
        recalled = [*trusted_memories, *candidate_memories]
        recalled_memories = tuple((item.memory.id, item.memory.text) for item in recalled)
        with self.store.session_factory() as db:
            requested_policy = db.get(InvestigationRecord, investigation_id).policy
            stored_checkpoint = db.get(InvestigationCheckpointRecord, investigation_id)
            resume_checkpoint = stored_checkpoint.payload if stored_checkpoint is not None else None
        if stored_checkpoint is not None and stored_checkpoint.status == "active":
            with self.store.session_factory.begin() as db:
                checkpoint = db.get(InvestigationCheckpointRecord, investigation_id)
                if checkpoint is not None:
                    checkpoint.resume_count += 1

        def persist_checkpoint(checkpoint: InvestigationRuntimeCheckpoint) -> None:
            payload = checkpoint.model_dump(mode="json")
            with self.store.session_factory.begin() as db:
                investigation = db.get(InvestigationRecord, investigation_id)
                if investigation is None:
                    raise LookupError("Investigation not found")
                stored = db.get(InvestigationCheckpointRecord, investigation_id)
                version = 1 if stored is None else stored.version + 1
                if stored is None:
                    stored = InvestigationCheckpointRecord(
                        investigation_id=investigation_id,
                        version=version,
                        schema_version=checkpoint.schema_version,
                        stage=checkpoint.stage,
                        status="completed" if checkpoint.stage == "completed" else "active",
                        budget_remaining=checkpoint.budget_remaining,
                        step_sequence=len(checkpoint.steps),
                        model_decision_sequence=len(checkpoint.model_decisions),
                        payload=payload,
                    )
                    db.add(stored)
                else:
                    stored.version = version
                    stored.schema_version = checkpoint.schema_version
                    stored.stage = checkpoint.stage
                    stored.status = "completed" if checkpoint.stage == "completed" else "active"
                    stored.budget_remaining = checkpoint.budget_remaining
                    stored.step_sequence = len(checkpoint.steps)
                    stored.model_decision_sequence = len(checkpoint.model_decisions)
                    stored.payload = payload
                investigation.budget_remaining = checkpoint.budget_remaining
                investigation.reasoning_phase = self._checkpoint_reasoning_phase(checkpoint.stage)
                investigation.version += 1
                db.add(
                    InvestigationEventRecord(
                        event_key=f"{investigation_id}:checkpoint:{version}",
                        investigation_id=investigation_id,
                        event_type="investigation.checkpointed",
                        payload={
                            "checkpoint_version": version,
                            "checkpoint_stage": checkpoint.stage,
                            "budget_remaining": checkpoint.budget_remaining,
                            "step_sequence": len(checkpoint.steps),
                            "model_decision_sequence": len(checkpoint.model_decisions),
                        },
                    )
                )
            if self.checkpoint_observer is not None:
                self.checkpoint_observer(checkpoint)

        result = self.policy_router.run(
            requested_policy,
            experiment_data,
            recalled_memories=recalled_memories,
            trace_scope=investigation_id,
            resume_checkpoint=resume_checkpoint,
            checkpoint_callback=persist_checkpoint if requested_policy == "llm" else None,
        )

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
                steps_by_evidence_id = {step.evidence_id: step for step in result.steps}
                for item in result.evidence:
                    stored_id = f"{investigation_id}_{item.id}"
                    evidence_ids[item.id] = stored_id
                    source_step = steps_by_evidence_id.get(item.id)
                    db.add(
                        EvidenceRecord(
                            id=stored_id,
                            investigation_id=investigation_id,
                            evidence_type=item.evidence_type,
                            source_type="tool",
                            action_name=source_step.action if source_step else "",
                            action_arguments=source_step.arguments if source_step else {},
                            observation=source_step.observation if source_step else item.summary,
                            summary=item.summary,
                            payload=item.payload,
                        )
                    )
                for item in result.hypotheses:
                    hypothesis_id = f"{investigation_id}_hyp_{item.code}"
                    db.add(
                        HypothesisRecord(
                            id=hypothesis_id,
                            investigation_id=investigation_id,
                            code=item.code,
                            statement=item.statement,
                            status=item.status,
                            confidence=item.confidence,
                        )
                    )
                    db.add(
                        InvestigationEventRecord(
                            event_key=f"{investigation_id}:hypothesis:{item.code}",
                            investigation_id=investigation_id,
                            event_type="hypothesis.updated",
                            payload={
                                "hypothesis_id": hypothesis_id,
                                "code": item.code,
                                "status": item.status,
                                "confidence": item.confidence,
                            },
                        )
                    )
                for step in result.steps:
                    evidence_item = next(item for item in result.evidence if item.id == step.evidence_id)
                    knowledge_versions = sorted(
                        {
                            str(item["version"])
                            for item in evidence_item.payload.get("items", [])
                            if isinstance(item, dict) and item.get("version")
                        }
                    )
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
                    db.add(
                        InvestigationEventRecord(
                            event_key=f"{investigation_id}:step:{step.sequence}",
                            investigation_id=investigation_id,
                            event_type="tool.completed",
                            payload={
                                "sequence": step.sequence,
                                "phase": step.phase.value,
                                "action": step.action,
                                "observation": step.observation,
                                "evidence_id": evidence_ids[step.evidence_id],
                                "evidence_type": evidence_item.evidence_type,
                                "knowledge_versions": knowledge_versions,
                                "budget_remaining": step.budget_remaining,
                                "batch_id": step.batch_id,
                                "reasoning_phase": (
                                    "preflight"
                                    if step.phase.value in {"triage", "data_quality"}
                                    else "adaptive_investigation"
                                ),
                            },
                        )
                    )
                for decision in result.model_decisions:
                    decision_id = f"{investigation_id}_decision_{decision.sequence}"
                    db.add(
                        ModelDecisionRecord(
                            id=decision_id,
                            investigation_id=investigation_id,
                            decision_type=decision.decision_type,
                            current_focus=decision.current_focus,
                            reason_summary=decision.reason_summary,
                            tool_name=decision.tool_name,
                            tool_arguments=decision.tool_arguments,
                            expected_signal=decision.expected_signal,
                            supporting_evidence_ids=[
                                evidence_ids[evidence_id]
                                for evidence_id in decision.supporting_evidence_ids
                            ],
                            conflicting_evidence_ids=[
                                evidence_ids[evidence_id]
                                for evidence_id in decision.conflicting_evidence_ids
                            ],
                            provider=decision.provider,
                            model=decision.model,
                            trace_id=decision.trace_id,
                            attempt_count=decision.attempt_count,
                            request_ids=list(decision.request_ids),
                            repair_attempted=decision.repair_attempted,
                            error_type=decision.error_type,
                        )
                    )
                    db.add(
                        InvestigationEventRecord(
                            event_key=f"{investigation_id}:model:{decision.sequence}",
                            investigation_id=investigation_id,
                            event_type="model.decision",
                            payload={
                                "decision_id": decision_id,
                                "decision_type": decision.decision_type,
                                "provider": decision.provider,
                                "model": decision.model,
                                "trace_id": decision.trace_id,
                                "attempt_count": decision.attempt_count,
                                "request_ids": list(decision.request_ids),
                                "repair_attempted": decision.repair_attempted,
                                "error_type": decision.error_type,
                            },
                        )
                    )
                decision_sequences = {decision.sequence for decision in result.model_decisions}
                for snapshot in result.context_snapshots:
                    db.add(
                        ContextSnapshotRecord(
                            id=f"{investigation_id}_ctx_{snapshot.sequence}",
                            investigation_id=investigation_id,
                            decision_id=(
                                f"{investigation_id}_decision_{snapshot.decision_sequence}"
                                if snapshot.decision_sequence in decision_sequences
                                else None
                            ),
                            sequence=snapshot.sequence,
                            payload={
                                **snapshot.payload,
                                "persistence_metadata": {
                                    "digest": snapshot.digest,
                                    "serialized_characters": snapshot.serialized_characters,
                                },
                            },
                        )
                    )
                investigation.status = result.status
                investigation.reasoning_phase = (
                    "adaptive_investigation" if result.status == "needs_human" else "resolution"
                )
                investigation.policy_used = result.policy_used
                investigation.degraded = result.degraded
                investigation.degradation_reason = result.degradation_reason
                investigation.recalled_memory_ids = [memory_id for memory_id, _ in recalled_memories]
                investigation.root_cause = result.root_cause
                investigation.confidence = result.confidence
                investigation.summary = result.summary
                investigation.proposed_action = result.proposed_action
                investigation.budget_remaining = result.budget_remaining
                investigation.version += 1
                if result.degraded:
                    db.add(
                        InvestigationEventRecord(
                            event_key=f"{investigation_id}:policy:degraded",
                            investigation_id=investigation_id,
                            event_type="policy.degraded",
                            payload={
                                "requested": result.policy_requested,
                                "used": result.policy_used,
                                "reason": result.degradation_reason,
                            },
                        )
                    )
                if result.status == "awaiting_approval":
                    approval_id = f"approval_{uuid4().hex[:20]}"
                    db.add(
                        ApprovalRequestRecord(
                            id=approval_id,
                            investigation_id=investigation_id,
                            action=result.proposed_action,
                            requested_by=investigation.created_by,
                        )
                    )
                    db.add(
                        InvestigationEventRecord(
                            event_key=f"{investigation_id}:approval:requested",
                            investigation_id=investigation_id,
                            event_type="approval.requested",
                            payload={
                                "approval_id": approval_id,
                                "action": result.proposed_action,
                                "status": "awaiting_approval",
                                "reasoning_phase": "resolution",
                            },
                        )
                    )
                elif result.status == "needs_human":
                    db.add(
                        InvestigationEventRecord(
                            event_key=f"{investigation_id}:needs_human",
                            investigation_id=investigation_id,
                            event_type="investigation.needs_human",
                            payload={
                                "reason": result.degradation_reason,
                                "reasoning_phase": investigation.reasoning_phase,
                            },
                        )
                    )
                else:
                    db.add(
                        InvestigationEventRecord(
                            event_key=f"{investigation_id}:completed",
                            investigation_id=investigation_id,
                            event_type="investigation.completed",
                            payload={
                                "root_cause": result.root_cause,
                                "confidence": result.confidence,
                                "action_executed": False,
                                "status": "completed",
                                "reasoning_phase": "resolution",
                            },
                        )
                    )

        detail = self.store.investigation_detail(investigation_id)
        assert detail is not None
        self.memory_repository.settle_persisted_detail(detail, experiment_id=experiment_id)
        return detail

    @staticmethod
    def _checkpoint_reasoning_phase(stage: str) -> str:
        if stage == "preflight":
            return "preflight"
        if stage.startswith("finalizer") or stage == "completed":
            return "synthesis"
        return "adaptive_investigation"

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
                    db.add(
                        InvestigationEventRecord(
                            event_key=f"{investigation.id}:approval:rejected",
                            investigation_id=investigation.id,
                            event_type="approval.rejected",
                            payload={
                                "approval_id": approval.id,
                                "comment": comment,
                                "status": "completed",
                                "reasoning_phase": "resolution",
                            },
                        )
                    )
                    db.add(
                        InvestigationEventRecord(
                            event_key=f"{investigation.id}:completed",
                            investigation_id=investigation.id,
                            event_type="investigation.completed",
                            payload={
                                "root_cause": investigation.root_cause,
                                "confidence": investigation.confidence,
                                "action_executed": False,
                                "recovery_verified": False,
                                "status": "completed",
                                "reasoning_phase": "resolution",
                            },
                        )
                    )
                else:
                    approval.status = "approved"
                    investigation.status = "verifying"
                    investigation.version += 1
                    db.add(
                        InvestigationEventRecord(
                            event_key=f"{investigation.id}:approval:approved",
                            investigation_id=investigation.id,
                            event_type="approval.approved",
                            payload={
                                "approval_id": approval.id,
                                "action": approval.action,
                                "status": "verifying",
                                "reasoning_phase": "resolution",
                            },
                        )
                    )
                    db.add(
                        OutboxEventRecord(
                            id=f"outbox_{uuid4().hex[:20]}",
                            aggregate_id=investigation.id,
                            event_type="action.execution_requested",
                            payload={"approval_id": approval.id, "investigation_id": investigation.id},
                        )
                    )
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
        experiment_id = self.store.experiment_id_for_investigation(investigation_id)
        self.memory_repository.settle_persisted_detail(detail, experiment_id=experiment_id)
        return detail

    def execute_approved_action(self, approval_id: str) -> dict:
        with self.store.session_factory() as db:
            approval = db.get(ApprovalRequestRecord, approval_id)
            if approval is None:
                raise LookupError("Approval not found")
            investigation_id = approval.investigation_id
            existing = db.scalar(
                select(ActionExecutionRecord).where(ActionExecutionRecord.approval_id == approval_id)
            )
            if existing is not None:
                detail = self.store.investigation_detail(investigation_id)
                assert detail is not None
                experiment_id = self.store.experiment_id_for_investigation(investigation_id)
                self.memory_repository.settle_persisted_detail(detail, experiment_id=experiment_id)
                return detail
            if approval.status != "approved":
                raise ApprovalConflictError("Action execution requires an approved request")
            action = approval.action

        execution = self.action_executor.execute(action, investigation_id)
        verification = self.action_executor.verify_recovery(investigation_id, execution)
        with self.store.session_factory.begin() as db:
            approval = db.get(ApprovalRequestRecord, approval_id)
            investigation = db.get(InvestigationRecord, investigation_id)
            if approval is None or investigation is None:
                raise LookupError("Approval or investigation not found")
            existing = db.scalar(
                select(ActionExecutionRecord).where(ActionExecutionRecord.approval_id == approval_id)
            )
            if existing is None:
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
                            "before_window_id": execution.before_window_id,
                            "after_window_id": execution.after_window_id,
                        },
                    )
                )
                db.add(
                    EvidenceRecord(
                        id=f"{investigation.id}_recovery",
                        investigation_id=investigation.id,
                        evidence_type="recovery",
                        summary=(
                            "Synthetic post-action metrics returned to the expected range."
                            if verification.recovered
                            else "Synthetic post-action metrics did not demonstrate recovery."
                        ),
                        payload={
                            "recovered": verification.recovered,
                            "source": verification.source,
                            "before_window_id": execution.before_window_id,
                            "after_window_id": execution.after_window_id,
                            "before": {
                                "treatment_rate": verification.before.treatment_rate,
                                "absolute_change": verification.before.absolute_change,
                                "p_value": verification.before.p_value,
                            },
                            "after": {
                                "treatment_rate": verification.after.treatment_rate,
                                "absolute_change": verification.after.absolute_change,
                                "p_value": verification.after.p_value,
                            },
                        },
                    )
                )
                approval.status = "executed"
                investigation.action_executed = True
                investigation.recovery_verified = verification.recovered
                investigation.status = "completed"
                outcome = "verified" if verification.recovered else "not verified"
                investigation.summary = f"{investigation.summary} Recovery was {outcome} after approved simulation."
                investigation.version += 1
                db.add(
                    InvestigationEventRecord(
                        event_key=f"{investigation.id}:approval:executed",
                        investigation_id=investigation.id,
                        event_type="approval.executed",
                        payload={
                            "approval_id": approval.id,
                            "action": approval.action,
                            "online_impact": execution.online_impact,
                            "status": "completed",
                            "reasoning_phase": "resolution",
                        },
                    )
                )
                db.add(
                    InvestigationEventRecord(
                        event_key=f"{investigation.id}:completed",
                        investigation_id=investigation.id,
                        event_type="investigation.completed",
                        payload={
                            "root_cause": investigation.root_cause,
                            "confidence": investigation.confidence,
                            "action_executed": True,
                            "recovery_verified": verification.recovered,
                            "status": "completed",
                            "reasoning_phase": "resolution",
                        },
                    )
                )

        detail = self.store.investigation_detail(investigation_id)
        assert detail is not None
        experiment_id = self.store.experiment_id_for_investigation(investigation_id)
        self.memory_repository.settle_persisted_detail(detail, experiment_id=experiment_id)
        return detail

    def record_feedback(
        self,
        *,
        investigation_id: str,
        actor_id: str,
        confirmed_root_cause: str,
        rating: int,
        comment: str,
        idempotency_key: str,
    ) -> dict:
        feedback = self.store.record_feedback(
            investigation_id=investigation_id,
            actor_id=actor_id,
            confirmed_root_cause=confirmed_root_cause,
            rating=rating,
            comment=comment,
            idempotency_key=idempotency_key,
        )
        experiment_id = self.store.experiment_id_for_investigation(investigation_id)
        self.memory_repository.record(
            IncidentMemory(
                id=f"memory_{feedback.id}",
                text=(
                    f"Forensics checkout conversion investigation {investigation_id} "
                    f"diagnosed root cause {confirmed_root_cause}."
                ),
                memory_type="episodic_incident",
                verification="verified",
                confidence=1.0,
                provenance_ids=(feedback.id,),
                tags=diagnosis_memory_tags(
                    experiment_id=experiment_id,
                    root_cause=confirmed_root_cause,
                ),
                created_at=memory_utc_now(),
            ),
            investigation_id=investigation_id,
        )
        with self.store.session_factory.begin() as db:
            event_key = f"{investigation_id}:feedback:{feedback.id}"
            exists = db.scalar(
                select(InvestigationEventRecord.id).where(InvestigationEventRecord.event_key == event_key)
            )
            if exists is None:
                db.add(
                    InvestigationEventRecord(
                        event_key=event_key,
                        investigation_id=investigation_id,
                        event_type="feedback.recorded",
                        payload={
                            "feedback_id": feedback.id,
                            "rating": rating,
                            "confirmed_root_cause": confirmed_root_cause,
                            "comment_treated_as_untrusted_data": True,
                        },
                    )
                )
        return {
            "id": feedback.id,
            "investigation_id": feedback.investigation_id,
            "confirmed_root_cause": feedback.confirmed_root_cause,
            "rating": feedback.rating,
            "comment": feedback.comment,
            "created_at": feedback.created_at,
        }
