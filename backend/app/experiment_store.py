from __future__ import annotations

from datetime import datetime, timezone
from typing import Any
from uuid import uuid4

from pwdlib import PasswordHash
from sqlalchemy import DateTime, Float, ForeignKey, JSON, String, UniqueConstraint, create_engine, delete, func, select
from sqlalchemy.orm import DeclarativeBase, Mapped, Session, mapped_column, sessionmaker

from app.experiment_statistics import compare_conversion_rates
from app.simulator import generate_scenario_suite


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
    policy: Mapped[str] = mapped_column(String(24), default="heuristic")
    budget_remaining: Mapped[float] = mapped_column(Float, default=12.0)
    version: Mapped[int] = mapped_column(default=1)
    root_cause: Mapped[str] = mapped_column(String(100), default="")
    confidence: Mapped[float] = mapped_column(Float, default=0.0)
    summary: Mapped[str] = mapped_column(String(1000), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now, onupdate=utc_now)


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
        self.session_factory = sessionmaker(self.engine, class_=Session, expire_on_commit=False)
        self.password_hash = PasswordHash.recommended()

    def init_schema(self) -> None:
        ExperimentBase.metadata.create_all(self.engine)

    def seed_if_empty(self) -> int:
        with self.session_factory() as db:
            count = db.scalar(select(func.count()).select_from(ExperimentRecord)) or 0
        return count if count else self.reset_demo()

    def reset_demo(self) -> int:
        with self.session_factory.begin() as db:
            for model in (IdempotencyRecord, InvestigationRecord, AlertRecord, ScenarioTruthRecord, ExperimentRecord, UserRecord):
                db.execute(delete(model))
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
            for scenario in generate_scenario_suite("test"):
                db.add(
                    ExperimentRecord(
                        id=scenario.id,
                        name=scenario.name,
                        status="running",
                        public_payload=scenario.public_payload(),
                    )
                )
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
        return 6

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
        return investigation

    def get_investigation(self, investigation_id: str) -> InvestigationRecord | None:
        with self.session_factory() as db:
            record = db.get(InvestigationRecord, investigation_id)
            if record:
                db.expunge(record)
            return record
