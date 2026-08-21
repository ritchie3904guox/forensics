from __future__ import annotations

from datetime import datetime, timezone
import json
from pathlib import Path
from typing import Any
from uuid import uuid4

from pwdlib import PasswordHash
from sqlalchemy import DateTime, Float, ForeignKey, Integer, JSON, String, UniqueConstraint, create_engine, delete, event, func, select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import DeclarativeBase, Mapped, Session, mapped_column, sessionmaker

from app.experiment_data import FunnelCounts, MaterializedExperimentData, MetricWindow
from app.experiment_statistics import compare_conversion_rates


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


class ExperimentBase(DeclarativeBase):
    pass


class UserRecord(ExperimentBase):
    __tablename__ = "experiment_users"

    id: Mapped[str] = mapped_column(String(40), primary_key=True)
    email: Mapped[str] = mapped_column(String(160), unique=True, index=True)
    display_name: Mapped[str] = mapped_column(String(120))
    role: Mapped[str] = mapped_column(String(24))
    password_hash: Mapped[str] = mapped_column(String(255))


class ExperimentRecord(ExperimentBase):
    __tablename__ = "experiments"

    id: Mapped[str] = mapped_column(String(80), primary_key=True)
    name: Mapped[str] = mapped_column(String(160))
    status: Mapped[str] = mapped_column(String(24), default="running")
    primary_metric: Mapped[str] = mapped_column(String(80), default="payment_conversion")
    scenario_label: Mapped[str] = mapped_column(String(24), default="synthetic")
    public_payload: Mapped[dict[str, Any]] = mapped_column(JSON)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)


class ScenarioTruthRecord(ExperimentBase):
    __tablename__ = "scenario_truths"

    experiment_id: Mapped[str] = mapped_column(ForeignKey("experiments.id", ondelete="CASCADE"), primary_key=True)
    root_cause: Mapped[str] = mapped_column(String(80))
    recommended_action: Mapped[str] = mapped_column(String(80))
    split: Mapped[str] = mapped_column(String(24))
    seed: Mapped[int] = mapped_column()


class ExperimentMetricWindowRecord(ExperimentBase):
    __tablename__ = "experiment_metric_windows"
    __table_args__ = (UniqueConstraint("experiment_id", "sequence", name="uq_experiment_metric_window_sequence"),)

    id: Mapped[str] = mapped_column(String(80), primary_key=True)
    experiment_id: Mapped[str] = mapped_column(ForeignKey("experiments.id", ondelete="CASCADE"), index=True)
    sequence: Mapped[int] = mapped_column(nullable=False)
    kind: Mapped[str] = mapped_column(String(24), nullable=False)
    action: Mapped[str] = mapped_column(String(80), default="", nullable=False)
    control: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False)
    treatment: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)


class AlertRecord(ExperimentBase):
    __tablename__ = "experiment_alerts"

    id: Mapped[str] = mapped_column(String(80), primary_key=True)
    experiment_id: Mapped[str] = mapped_column(ForeignKey("experiments.id", ondelete="CASCADE"), index=True)
    title: Mapped[str] = mapped_column(String(200))
    severity: Mapped[str] = mapped_column(String(24))
    status: Mapped[str] = mapped_column(String(24), default="open")
    detected_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)


class InvestigationRecord(ExperimentBase):
    __tablename__ = "investigations"

    id: Mapped[str] = mapped_column(String(40), primary_key=True)
    alert_id: Mapped[str] = mapped_column(ForeignKey("experiment_alerts.id", ondelete="CASCADE"), index=True)
    created_by: Mapped[str] = mapped_column(ForeignKey("experiment_users.id"))
    status: Mapped[str] = mapped_column(String(32), default="pending")
    reasoning_phase: Mapped[str] = mapped_column(String(32), default="preflight", nullable=False)
    policy: Mapped[str] = mapped_column(String(24), default="heuristic")
    policy_used: Mapped[str] = mapped_column(String(24), default="heuristic")
    degraded: Mapped[bool] = mapped_column(default=False)
    degradation_reason: Mapped[str] = mapped_column(String(500), default="")
    budget_remaining: Mapped[float] = mapped_column(Float, default=12.0)
    version: Mapped[int] = mapped_column(default=1)
    root_cause: Mapped[str] = mapped_column(String(100), default="")
    confidence: Mapped[float] = mapped_column(Float, default=0.0)
    summary: Mapped[str] = mapped_column(String(1000), default="")
    proposed_action: Mapped[str] = mapped_column(String(80), default="")
    action_executed: Mapped[bool] = mapped_column(default=False)
    recovery_verified: Mapped[bool] = mapped_column(default=False)
    recalled_memory_ids: Mapped[list[str]] = mapped_column(JSON, default=list)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now, onupdate=utc_now)


class InvestigationCheckpointRecord(ExperimentBase):
    """Latest durable Planner runtime snapshot for one investigation."""

    __tablename__ = "investigation_checkpoints"

    investigation_id: Mapped[str] = mapped_column(
        ForeignKey("investigations.id", ondelete="CASCADE"), primary_key=True
    )
    version: Mapped[int] = mapped_column(default=1, nullable=False)
    schema_version: Mapped[int] = mapped_column(default=1, nullable=False)
    stage: Mapped[str] = mapped_column(String(32), nullable=False)
    status: Mapped[str] = mapped_column(String(24), default="active", nullable=False, index=True)
    budget_remaining: Mapped[float] = mapped_column(Float, nullable=False)
    step_sequence: Mapped[int] = mapped_column(default=0, nullable=False)
    model_decision_sequence: Mapped[int] = mapped_column(default=0, nullable=False)
    resume_count: Mapped[int] = mapped_column(default=0, nullable=False)
    payload: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now, onupdate=utc_now)


class EvidenceRecord(ExperimentBase):
    __tablename__ = "investigation_evidence"

    id: Mapped[str] = mapped_column(String(80), primary_key=True)
    investigation_id: Mapped[str] = mapped_column(ForeignKey("investigations.id", ondelete="CASCADE"), index=True)
    evidence_type: Mapped[str] = mapped_column(String(40))
    source_type: Mapped[str] = mapped_column(String(40), default="legacy", nullable=False)
    action_name: Mapped[str] = mapped_column(String(80), default="", nullable=False)
    action_arguments: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict, nullable=False)
    observation: Mapped[str] = mapped_column(String(1000), default="", nullable=False)
    summary: Mapped[str] = mapped_column(String(1000))
    payload: Mapped[dict[str, Any]] = mapped_column(JSON)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)


class HypothesisRecord(ExperimentBase):
    __tablename__ = "investigation_hypotheses"

    id: Mapped[str] = mapped_column(String(80), primary_key=True)
    investigation_id: Mapped[str] = mapped_column(ForeignKey("investigations.id", ondelete="CASCADE"), index=True)
    code: Mapped[str] = mapped_column(String(100), nullable=False)
    statement: Mapped[str] = mapped_column(String(1000), nullable=False)
    status: Mapped[str] = mapped_column(String(32), default="active", nullable=False)
    confidence: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    source_decision_id: Mapped[str | None] = mapped_column(String(80), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)


class ModelDecisionRecord(ExperimentBase):
    __tablename__ = "investigation_model_decisions"

    id: Mapped[str] = mapped_column(String(80), primary_key=True)
    investigation_id: Mapped[str] = mapped_column(ForeignKey("investigations.id", ondelete="CASCADE"), index=True)
    decision_type: Mapped[str] = mapped_column(String(40), nullable=False)
    current_focus: Mapped[str] = mapped_column(String(1000), nullable=False)
    reason_summary: Mapped[str] = mapped_column(String(2000), nullable=False)
    tool_name: Mapped[str] = mapped_column(String(80), default="", nullable=False)
    tool_arguments: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict, nullable=False)
    expected_signal: Mapped[str] = mapped_column(String(1000), default="", nullable=False)
    supporting_evidence_ids: Mapped[list[str]] = mapped_column(JSON, default=list, nullable=False)
    conflicting_evidence_ids: Mapped[list[str]] = mapped_column(JSON, default=list, nullable=False)
    provider: Mapped[str] = mapped_column(String(40), default="", nullable=False)
    model: Mapped[str] = mapped_column(String(120), default="", nullable=False)
    trace_id: Mapped[str] = mapped_column(String(120), default="", nullable=False)
    attempt_count: Mapped[int] = mapped_column(default=0, nullable=False)
    request_ids: Mapped[list[str]] = mapped_column(JSON, default=list, nullable=False)
    repair_attempted: Mapped[bool] = mapped_column(default=False, nullable=False)
    error_type: Mapped[str] = mapped_column(String(80), default="", nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)


class ContextSnapshotRecord(ExperimentBase):
    __tablename__ = "investigation_context_snapshots"
    __table_args__ = (UniqueConstraint("investigation_id", "sequence", name="uq_investigation_context_sequence"),)

    id: Mapped[str] = mapped_column(String(80), primary_key=True)
    investigation_id: Mapped[str] = mapped_column(ForeignKey("investigations.id", ondelete="CASCADE"), index=True)
    decision_id: Mapped[str | None] = mapped_column(String(80), nullable=True)
    sequence: Mapped[int] = mapped_column(nullable=False)
    payload: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)


class InvestigationStepRecord(ExperimentBase):
    __tablename__ = "investigation_steps"
    __table_args__ = (UniqueConstraint("investigation_id", "sequence", name="uq_investigation_step_sequence"),)

    id: Mapped[str] = mapped_column(String(80), primary_key=True)
    investigation_id: Mapped[str] = mapped_column(ForeignKey("investigations.id", ondelete="CASCADE"), index=True)
    sequence: Mapped[int] = mapped_column()
    phase: Mapped[str] = mapped_column(String(32))
    action: Mapped[str] = mapped_column(String(80))
    arguments: Mapped[dict[str, Any]] = mapped_column(JSON)
    observation: Mapped[str] = mapped_column(String(1000))
    evidence_id: Mapped[str] = mapped_column(ForeignKey("investigation_evidence.id"))
    cost: Mapped[float] = mapped_column(Float)
    budget_remaining: Mapped[float] = mapped_column(Float)
    batch_id: Mapped[str] = mapped_column(String(80))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)


class ApprovalRequestRecord(ExperimentBase):
    __tablename__ = "approval_requests"

    id: Mapped[str] = mapped_column(String(80), primary_key=True)
    investigation_id: Mapped[str] = mapped_column(ForeignKey("investigations.id", ondelete="CASCADE"), unique=True)
    action: Mapped[str] = mapped_column(String(80))
    status: Mapped[str] = mapped_column(String(24), default="pending")
    requested_by: Mapped[str] = mapped_column(ForeignKey("experiment_users.id"))
    decided_by: Mapped[str | None] = mapped_column(ForeignKey("experiment_users.id"), nullable=True)
    comment: Mapped[str] = mapped_column(String(1000), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now, onupdate=utc_now)


class ActionExecutionRecord(ExperimentBase):
    __tablename__ = "action_executions"

    id: Mapped[str] = mapped_column(String(80), primary_key=True)
    approval_id: Mapped[str] = mapped_column(ForeignKey("approval_requests.id", ondelete="CASCADE"), unique=True)
    investigation_id: Mapped[str] = mapped_column(ForeignKey("investigations.id", ondelete="CASCADE"), index=True)
    action: Mapped[str] = mapped_column(String(80))
    status: Mapped[str] = mapped_column(String(24), default="executed")
    result: Mapped[dict[str, Any]] = mapped_column(JSON)
    executed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)


class InvestigationEventRecord(ExperimentBase):
    __tablename__ = "investigation_events"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    event_key: Mapped[str] = mapped_column(String(120), unique=True)
    investigation_id: Mapped[str] = mapped_column(ForeignKey("investigations.id", ondelete="CASCADE"), index=True)
    event_type: Mapped[str] = mapped_column(String(48))
    payload: Mapped[dict[str, Any]] = mapped_column(JSON)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)


class OutboxEventRecord(ExperimentBase):
    __tablename__ = "outbox_events"

    id: Mapped[str] = mapped_column(String(80), primary_key=True)
    aggregate_id: Mapped[str] = mapped_column(String(80), index=True)
    event_type: Mapped[str] = mapped_column(String(80))
    payload: Mapped[dict[str, Any]] = mapped_column(JSON)
    status: Mapped[str] = mapped_column(String(24), default="pending", index=True)
    attempts: Mapped[int] = mapped_column(default=0)
    last_error: Mapped[str] = mapped_column(String(1000), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)
    locked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    published_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class IncidentMemoryRecord(ExperimentBase):
    __tablename__ = "incident_memories"

    id: Mapped[str] = mapped_column(String(80), primary_key=True)
    fingerprint: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    investigation_id: Mapped[str] = mapped_column(String(80), index=True)
    text: Mapped[str] = mapped_column(String(4000))
    memory_type: Mapped[str] = mapped_column(String(40))
    verification: Mapped[str] = mapped_column(String(24), index=True)
    confidence: Mapped[float] = mapped_column(Float)
    provenance_ids: Mapped[list[str]] = mapped_column(JSON)
    tags: Mapped[dict[str, str]] = mapped_column(JSON)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    semantic_key: Mapped[str] = mapped_column(String(255), default="", index=True, nullable=False)
    support_count: Mapped[int] = mapped_column(default=1, nullable=False)
    support_investigation_ids: Mapped[list[str]] = mapped_column(JSON, default=list, nullable=False)
    verified_support_investigation_ids: Mapped[list[str]] = mapped_column(
        JSON, default=list, nullable=False
    )
    supersedes_id: Mapped[str | None] = mapped_column(String(80), nullable=True)
    revision: Mapped[int] = mapped_column(default=1, nullable=False)
    indexed_revision: Mapped[int] = mapped_column(default=0, nullable=False)
    indexed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class MemorySupportRecord(ExperimentBase):
    __tablename__ = "memory_supports"
    __table_args__ = (
        UniqueConstraint(
            "memory_id",
            "investigation_id",
            name="uq_memory_support_investigation",
        ),
    )

    id: Mapped[str] = mapped_column(String(80), primary_key=True)
    memory_id: Mapped[str] = mapped_column(
        ForeignKey("incident_memories.id", ondelete="CASCADE"), index=True
    )
    investigation_id: Mapped[str] = mapped_column(String(80), index=True)
    verification: Mapped[str] = mapped_column(String(24), index=True)
    subject: Mapped[str] = mapped_column(String(255), default="", index=True)
    predicate: Mapped[str] = mapped_column(String(120), default="")
    value: Mapped[str] = mapped_column(String(255), default="")
    provenance_ids: Mapped[list[str]] = mapped_column(JSON, default=list, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)


class MemoryConflictRecord(ExperimentBase):
    __tablename__ = "memory_conflicts"
    __table_args__ = (
        UniqueConstraint("memory_id", "conflicting_memory_id", name="uq_memory_conflict_pair"),
    )

    id: Mapped[str] = mapped_column(String(80), primary_key=True)
    memory_id: Mapped[str] = mapped_column(ForeignKey("incident_memories.id", ondelete="CASCADE"))
    conflicting_memory_id: Mapped[str] = mapped_column(ForeignKey("incident_memories.id", ondelete="CASCADE"))
    status: Mapped[str] = mapped_column(String(24), default="pending")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)


class EvaluationRunRecord(ExperimentBase):
    __tablename__ = "evaluation_runs"

    id: Mapped[str] = mapped_column(String(80), primary_key=True)
    policy_version: Mapped[str] = mapped_column(String(120))
    data_split: Mapped[str] = mapped_column(String(24))
    episodes: Mapped[int] = mapped_column()
    synthetic_data: Mapped[bool] = mapped_column(default=True)
    training: Mapped[dict[str, Any]] = mapped_column(JSON)
    metrics: Mapped[dict[str, Any]] = mapped_column(JSON)
    superiority_claim: Mapped[str] = mapped_column(String(500))
    artifact_uri: Mapped[str] = mapped_column(String(500))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)


class InvestigationFeedbackRecord(ExperimentBase):
    __tablename__ = "investigation_feedback"

    id: Mapped[str] = mapped_column(String(80), primary_key=True)
    investigation_id: Mapped[str] = mapped_column(ForeignKey("investigations.id", ondelete="CASCADE"), index=True)
    actor_id: Mapped[str] = mapped_column(ForeignKey("experiment_users.id"))
    confirmed_root_cause: Mapped[str] = mapped_column(String(100))
    rating: Mapped[int] = mapped_column()
    comment: Mapped[str] = mapped_column(String(2000), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)


class IdempotencyRecord(ExperimentBase):
    __tablename__ = "idempotency_records"
    __table_args__ = (UniqueConstraint("actor_id", "idempotency_key", "operation", name="uq_idempotent_operation"),)

    id: Mapped[str] = mapped_column(String(40), primary_key=True)
    actor_id: Mapped[str] = mapped_column(String(40), index=True)
    idempotency_key: Mapped[str] = mapped_column(String(160))
    operation: Mapped[str] = mapped_column(String(80))
    resource_id: Mapped[str] = mapped_column(String(80))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)


class ExperimentStore:
    def __init__(self, database_url: str):
        kwargs = {"connect_args": {"check_same_thread": False}} if database_url.startswith("sqlite") else {}
        self.engine = create_engine(database_url, future=True, pool_pre_ping=True, **kwargs)
        if database_url.startswith("sqlite"):
            event.listen(self.engine, "connect", self._enable_sqlite_foreign_keys)
        self.session_factory = sessionmaker(self.engine, class_=Session, expire_on_commit=False)
        self.password_hash = PasswordHash.recommended()

    @staticmethod
    def _enable_sqlite_foreign_keys(dbapi_connection: Any, _connection_record: Any) -> None:
        cursor = dbapi_connection.cursor()
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.close()

    def init_schema(self) -> None:
        ExperimentBase.metadata.create_all(self.engine)

    def ping(self) -> None:
        with self.engine.connect() as connection:
            connection.execute(text("SELECT 1")).scalar_one()

    def seed_synthetic_if_empty(self) -> int:
        try:
            with self.session_factory.begin() as db:
                count = db.scalar(select(func.count()).select_from(ExperimentRecord)) or 0
                if count:
                    return count
                self._add_synthetic_dataset(db)
        except IntegrityError:
            with self.session_factory() as db:
                count = db.scalar(select(func.count()).select_from(ExperimentRecord)) or 0
            if count:
                return count
            raise
        return 6

    def reset_demo(self) -> int:
        with self.session_factory.begin() as db:
            for model in (
                EvaluationRunRecord,
                MemoryConflictRecord,
                MemorySupportRecord,
                IncidentMemoryRecord,
                InvestigationEventRecord,
                ActionExecutionRecord,
                ApprovalRequestRecord,
                InvestigationStepRecord,
                ContextSnapshotRecord,
                ModelDecisionRecord,
                HypothesisRecord,
                EvidenceRecord,
                InvestigationFeedbackRecord,
                IdempotencyRecord,
                OutboxEventRecord,
                InvestigationCheckpointRecord,
                InvestigationRecord,
                AlertRecord,
                ExperimentMetricWindowRecord,
                ScenarioTruthRecord,
                ExperimentRecord,
                UserRecord,
            ):
                db.execute(delete(model))
            self._add_synthetic_dataset(db)
        return 6

    def _add_synthetic_dataset(self, db: Session) -> None:
        from app.simulator import generate_scenario_suite

        password = self.password_hash.hash("demo123")
        for role in ("operator", "analyst", "approver"):
            db.add(
                UserRecord(
                    id=f"user_{role}",
                    email=f"{role}@demo.local",
                    display_name=role.title(),
                    role=role,
                    password_hash=password,
                )
            )
        scenarios = generate_scenario_suite("test")
        for scenario in scenarios:
            db.add(
                ExperimentRecord(
                    id=scenario.id,
                    name=scenario.name,
                    status="running",
                    public_payload=scenario.public_payload(),
                )
            )
            db.flush()
            db.add(
                ExperimentMetricWindowRecord(
                    id=f"window_{scenario.id}_baseline",
                    experiment_id=scenario.id,
                    sequence=0,
                    kind="baseline",
                    action="",
                    control={
                        "exposures": scenario.control.exposures,
                        "clicks": scenario.control.clicks,
                        "add_to_carts": scenario.control.add_to_carts,
                        "orders": scenario.control.orders,
                        "payments": scenario.control.payments,
                    },
                    treatment={
                        "exposures": scenario.treatment.exposures,
                        "clicks": scenario.treatment.clicks,
                        "add_to_carts": scenario.treatment.add_to_carts,
                        "orders": scenario.treatment.orders,
                        "payments": scenario.treatment.payments,
                    },
                )
            )
        db.flush()
        for scenario in scenarios:
            db.add(
                ScenarioTruthRecord(
                    experiment_id=scenario.id,
                    root_cause=scenario.hidden_root_cause,
                    recommended_action=scenario.recommended_action,
                    split=scenario.split,
                    seed=scenario.seed,
                )
            )
            db.add(
                AlertRecord(
                    id=f"alert_{scenario.id}",
                    experiment_id=scenario.id,
                    title="Payment conversion requires investigation",
                    severity="low" if scenario.hidden_root_cause == "normal_fluctuation" else "high",
                )
            )
        baseline_path = Path(__file__).with_name("evaluation_baseline.json")
        if baseline_path.exists():
            baseline = json.loads(baseline_path.read_text(encoding="utf-8"))
            db.add(
                EvaluationRunRecord(
                    id="evaluation_iql_seed_42_v1",
                    policy_version=baseline["policy_version"],
                    data_split=baseline["split"],
                    episodes=baseline["episodes"],
                    synthetic_data=baseline["synthetic_data"],
                    training=baseline["training"],
                    metrics=baseline["metrics"],
                    superiority_claim=baseline["superiority_claim"],
                    artifact_uri=baseline["artifact_uri"],
                )
            )

    def authenticate(self, email: str, password: str) -> UserRecord | None:
        with self.session_factory() as db:
            user = db.scalar(select(UserRecord).where(UserRecord.email == email.lower()))
            if not user or not self.password_hash.verify(password, user.password_hash):
                return None
            db.expunge(user)
            return user

    def get_user(self, user_id: str) -> UserRecord | None:
        with self.session_factory() as db:
            user = db.get(UserRecord, user_id)
            if user:
                db.expunge(user)
            return user

    def list_experiments(self) -> list[dict[str, Any]]:
        with self.session_factory() as db:
            records = list(db.scalars(select(ExperimentRecord).order_by(ExperimentRecord.id)))
        results = []
        for record in records:
            control = record.public_payload["control"]
            treatment = record.public_payload["treatment"]
            comparison = compare_conversion_rates(
                control["payments"],
                control["exposures"],
                treatment["payments"],
                treatment["exposures"],
            )
            results.append(
                {
                    "id": record.id,
                    "name": record.name,
                    "status": record.status,
                    "primary_metric": record.primary_metric,
                    "scenario_label": record.scenario_label,
                    "control_rate": comparison.control_rate,
                    "treatment_rate": comparison.treatment_rate,
                    "relative_change": comparison.relative_change,
                }
            )
        return results

    def list_alerts(self) -> list[AlertRecord]:
        with self.session_factory() as db:
            records = list(db.scalars(select(AlertRecord).order_by(AlertRecord.id)))
            for record in records:
                db.expunge(record)
            return records

    def list_evaluations(self) -> list[dict[str, Any]]:
        with self.session_factory() as db:
            records = list(db.scalars(select(EvaluationRunRecord).order_by(EvaluationRunRecord.created_at.desc())))
            return [
                {
                    "id": record.id,
                    "policy_version": record.policy_version,
                    "split": record.data_split,
                    "episodes": record.episodes,
                    "synthetic_data": record.synthetic_data,
                    "training": record.training,
                    "metrics": record.metrics,
                    "superiority_claim": record.superiority_claim,
                    "artifact_uri": record.artifact_uri,
                    "created_at": record.created_at,
                }
                for record in records
            ]

    def create_investigation(self, alert_id: str, actor_id: str, idempotency_key: str, policy: str) -> InvestigationRecord:
        operation = f"investigate:{alert_id}"
        with self.session_factory.begin() as db:
            if not db.get(AlertRecord, alert_id):
                raise LookupError("Alert not found")
            existing = db.scalar(
                select(IdempotencyRecord).where(
                    IdempotencyRecord.actor_id == actor_id,
                    IdempotencyRecord.idempotency_key == idempotency_key,
                    IdempotencyRecord.operation == operation,
                )
            )
            if existing:
                investigation = db.get(InvestigationRecord, existing.resource_id)
                assert investigation is not None
                return investigation
            investigation = InvestigationRecord(
                id=f"inv_{uuid4().hex[:20]}",
                alert_id=alert_id,
                created_by=actor_id,
                policy=policy,
            )
            db.add(investigation)
            db.add(
                IdempotencyRecord(
                    id=f"idem_{uuid4().hex[:20]}",
                    actor_id=actor_id,
                    idempotency_key=idempotency_key,
                    operation=operation,
                    resource_id=investigation.id,
                )
            )
            db.add(
                OutboxEventRecord(
                    id=f"outbox_{uuid4().hex[:20]}",
                    aggregate_id=investigation.id,
                    event_type="investigation.requested",
                    payload={"investigation_id": investigation.id, "alert_id": alert_id, "policy": policy},
                )
            )
        return investigation

    def record_feedback(
        self,
        *,
        investigation_id: str,
        actor_id: str,
        confirmed_root_cause: str,
        rating: int,
        comment: str,
        idempotency_key: str,
    ) -> InvestigationFeedbackRecord:
        operation = f"feedback:{investigation_id}"
        with self.session_factory.begin() as db:
            if db.get(InvestigationRecord, investigation_id) is None:
                raise LookupError("Investigation not found")
            existing = db.scalar(
                select(IdempotencyRecord).where(
                    IdempotencyRecord.actor_id == actor_id,
                    IdempotencyRecord.idempotency_key == idempotency_key,
                    IdempotencyRecord.operation == operation,
                )
            )
            if existing is not None:
                record = db.get(InvestigationFeedbackRecord, existing.resource_id)
                assert record is not None
                return record
            record = InvestigationFeedbackRecord(
                id=f"feedback_{uuid4().hex[:20]}",
                investigation_id=investigation_id,
                actor_id=actor_id,
                confirmed_root_cause=confirmed_root_cause,
                rating=rating,
                comment=comment,
            )
            db.add(record)
            db.add(
                IdempotencyRecord(
                    id=f"idem_{uuid4().hex[:20]}",
                    actor_id=actor_id,
                    idempotency_key=idempotency_key,
                    operation=operation,
                    resource_id=record.id,
                )
            )
        return record

    def get_investigation(self, investigation_id: str) -> InvestigationRecord | None:
        with self.session_factory() as db:
            record = db.get(InvestigationRecord, investigation_id)
            if record:
                db.expunge(record)
            return record

    def scenario_identity_for_investigation(self, investigation_id: str) -> tuple[str, int, str, str]:
        with self.session_factory() as db:
            row = db.execute(
                select(
                    AlertRecord.experiment_id,
                    ScenarioTruthRecord.seed,
                    ScenarioTruthRecord.split,
                    ScenarioTruthRecord.root_cause,
                )
                .join(InvestigationRecord, InvestigationRecord.alert_id == AlertRecord.id)
                .join(ScenarioTruthRecord, ScenarioTruthRecord.experiment_id == AlertRecord.experiment_id)
                .where(InvestigationRecord.id == investigation_id)
            ).one_or_none()
            if row is None:
                raise LookupError("Investigation not found")
            return row.experiment_id, row.seed, row.split, row.root_cause

    def experiment_id_for_investigation(self, investigation_id: str) -> str:
        with self.session_factory() as db:
            experiment_id = db.scalar(
                select(AlertRecord.experiment_id)
                .join(InvestigationRecord, InvestigationRecord.alert_id == AlertRecord.id)
                .where(InvestigationRecord.id == investigation_id)
            )
            if experiment_id is None:
                raise LookupError("Investigation not found")
            return experiment_id

    def experiment_data_for_investigation(self, investigation_id: str) -> MaterializedExperimentData:
        with self.session_factory() as db:
            row = db.execute(
                select(ExperimentRecord.id, ExperimentRecord.name, ExperimentRecord.public_payload)
                .join(AlertRecord, AlertRecord.experiment_id == ExperimentRecord.id)
                .join(InvestigationRecord, InvestigationRecord.alert_id == AlertRecord.id)
                .where(InvestigationRecord.id == investigation_id)
            ).one_or_none()
            if row is None:
                raise LookupError("Investigation not found")
            return MaterializedExperimentData.from_payload(row.id, row.name, row.public_payload)

    @staticmethod
    def _metric_window(record: ExperimentMetricWindowRecord) -> MetricWindow:
        return MetricWindow(
            id=record.id,
            experiment_id=record.experiment_id,
            sequence=record.sequence,
            kind=record.kind,
            action=record.action,
            control=FunnelCounts(**record.control),
            treatment=FunnelCounts(**record.treatment),
        )

    def metric_window(self, window_id: str) -> MetricWindow:
        with self.session_factory() as db:
            record = db.get(ExperimentMetricWindowRecord, window_id)
            if record is None:
                raise LookupError("Metric window not found")
            return self._metric_window(record)

    def simulate_action(self, investigation_id: str, action: str) -> tuple[MetricWindow, MetricWindow]:
        """Apply an action to public synthetic state and materialize the next metric window."""
        experiment_id = self.experiment_id_for_investigation(investigation_id)
        with self.session_factory.begin() as db:
            experiment = db.get(ExperimentRecord, experiment_id)
            if experiment is None:
                raise LookupError("Experiment not found")
            deterministic_window_id = f"window_{investigation_id}_{action}"
            existing_after = db.get(ExperimentMetricWindowRecord, deterministic_window_id)
            if existing_after is not None:
                existing_before = db.scalar(
                    select(ExperimentMetricWindowRecord).where(
                        ExperimentMetricWindowRecord.experiment_id == experiment_id,
                        ExperimentMetricWindowRecord.sequence == existing_after.sequence - 1,
                    )
                )
                if existing_before is None:
                    raise LookupError("Pre-action metric window not found")
                return self._metric_window(existing_before), self._metric_window(existing_after)
            before_record = db.scalar(
                select(ExperimentMetricWindowRecord)
                .where(ExperimentMetricWindowRecord.experiment_id == experiment_id)
                .order_by(ExperimentMetricWindowRecord.sequence.desc())
                .limit(1)
            )
            if before_record is None:
                raise LookupError("Baseline metric window not found")

            signal_types = {item["signal_type"] for item in experiment.public_payload.get("signals", ())}
            action_signal = {
                "rollback_release": "release",
                "pause_variant": "inventory",
            }
            treatment = dict(before_record.treatment)
            if action_signal.get(action) in signal_types:
                control_rate = before_record.control["payments"] / before_record.control["exposures"]
                treatment["payments"] = round(treatment["exposures"] * control_rate)

            public_payload = dict(experiment.public_payload)
            public_payload["treatment"] = treatment
            experiment.public_payload = public_payload

            sequence = before_record.sequence + 1
            after_record = ExperimentMetricWindowRecord(
                id=deterministic_window_id,
                experiment_id=experiment_id,
                sequence=sequence,
                kind="post_action",
                action=action,
                control=dict(before_record.control),
                treatment=treatment,
            )
            db.add(after_record)
            db.flush()
            before = self._metric_window(before_record)
            after = self._metric_window(after_record)
        return before, after

    def has_investigation_steps(self, investigation_id: str) -> bool:
        with self.session_factory() as db:
            count = db.scalar(
                select(func.count()).select_from(InvestigationStepRecord).where(
                    InvestigationStepRecord.investigation_id == investigation_id
                )
            )
            return bool(count)

    def investigation_detail(self, investigation_id: str) -> dict[str, Any] | None:
        with self.session_factory() as db:
            investigation = db.get(InvestigationRecord, investigation_id)
            if investigation is None:
                return None
            steps = list(
                db.scalars(
                    select(InvestigationStepRecord)
                    .where(InvestigationStepRecord.investigation_id == investigation_id)
                    .order_by(InvestigationStepRecord.sequence)
                )
            )
            evidence = list(
                db.scalars(
                    select(EvidenceRecord)
                    .where(EvidenceRecord.investigation_id == investigation_id)
                    .order_by(EvidenceRecord.created_at, EvidenceRecord.id)
                )
            )
            hypotheses = list(
                db.scalars(
                    select(HypothesisRecord)
                    .where(HypothesisRecord.investigation_id == investigation_id)
                    .order_by(HypothesisRecord.created_at, HypothesisRecord.id)
                )
            )
            model_decisions = list(
                db.scalars(
                    select(ModelDecisionRecord)
                    .where(ModelDecisionRecord.investigation_id == investigation_id)
                    .order_by(ModelDecisionRecord.created_at, ModelDecisionRecord.id)
                )
            )
            approval = db.scalar(
                select(ApprovalRequestRecord).where(ApprovalRequestRecord.investigation_id == investigation_id)
            )
            return {
                "id": investigation.id,
                "alert_id": investigation.alert_id,
                "status": investigation.status,
                "reasoning_phase": investigation.reasoning_phase,
                "policy": investigation.policy,
                "policy_used": investigation.policy_used,
                "degraded": investigation.degraded,
                "degradation_reason": investigation.degradation_reason,
                "needs_human_reason": (
                    investigation.degradation_reason if investigation.status == "needs_human" else ""
                ),
                "budget_remaining": investigation.budget_remaining,
                "version": investigation.version,
                "root_cause": investigation.root_cause,
                "confidence": investigation.confidence,
                "summary": investigation.summary,
                "proposed_action": investigation.proposed_action,
                "action_executed": investigation.action_executed,
                "recovery_verified": investigation.recovery_verified,
                "recalled_memory_ids": investigation.recalled_memory_ids or [],
                "steps": [
                    {
                        "sequence": item.sequence,
                        "phase": item.phase,
                        "action": item.action,
                        "arguments": item.arguments,
                        "observation": item.observation,
                        "evidence_id": item.evidence_id,
                        "cost": item.cost,
                        "budget_remaining": item.budget_remaining,
                        "batch_id": item.batch_id,
                    }
                    for item in steps
                ],
                "evidence": [
                    {
                        "id": item.id,
                        "evidence_type": item.evidence_type,
                        "source_type": item.source_type,
                        "action_name": item.action_name,
                        "action_arguments": item.action_arguments,
                        "observation": item.observation,
                        "summary": item.summary,
                        "payload": item.payload,
                    }
                    for item in evidence
                ],
                "hypotheses": [
                    {
                        "id": item.id,
                        "code": item.code,
                        "statement": item.statement,
                        "status": item.status,
                        "confidence": item.confidence,
                        "source_decision_id": item.source_decision_id,
                    }
                    for item in hypotheses
                ],
                "model_decisions": [
                    {
                        "id": item.id,
                        "decision_type": item.decision_type,
                        "current_focus": item.current_focus,
                        "reason_summary": item.reason_summary,
                        "tool_name": item.tool_name,
                        "tool_arguments": item.tool_arguments,
                        "expected_signal": item.expected_signal,
                        "supporting_evidence_ids": item.supporting_evidence_ids,
                        "conflicting_evidence_ids": item.conflicting_evidence_ids,
                        "provider": item.provider,
                        "model": item.model,
                        "trace_id": item.trace_id,
                        "attempt_count": item.attempt_count,
                        "request_ids": item.request_ids,
                        "repair_attempted": item.repair_attempted,
                        "error_type": item.error_type,
                    }
                    for item in model_decisions
                ],
                "knowledge_versions": sorted(
                    {
                        str(runbook["version"])
                        for item in evidence
                        for runbook in item.payload.get("items", [])
                        if item.evidence_type == "runbook" and runbook.get("version")
                    }
                ),
                "approval": None
                if approval is None
                else {
                    "id": approval.id,
                    "action": approval.action,
                    "status": approval.status,
                    "comment": approval.comment,
                },
            }

    def list_investigation_events(self, investigation_id: str, after_id: int = 0) -> list[InvestigationEventRecord]:
        with self.session_factory() as db:
            records = list(
                db.scalars(
                    select(InvestigationEventRecord)
                    .where(
                        InvestigationEventRecord.investigation_id == investigation_id,
                        InvestigationEventRecord.id > after_id,
                    )
                    .order_by(InvestigationEventRecord.id)
                )
            )
            for record in records:
                db.expunge(record)
            return records
