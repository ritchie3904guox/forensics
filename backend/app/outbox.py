from __future__ import annotations

from datetime import timedelta
from typing import Any, Protocol

from sqlalchemy import or_, select, update

from app.experiment_store import ExperimentStore, OutboxEventRecord, utc_now
from app.investigation_service import InvestigationService


class OutboxJobQueue(Protocol):
    def enqueue(self) -> None: ...


class InlineOutboxJobQueue:
    def __init__(self, dispatcher: OutboxDispatcher):
        self.dispatcher = dispatcher

    def enqueue(self) -> None:
        self.dispatcher.dispatch_pending(limit=50)


class OutboxDispatcher:
    """At-least-once dispatcher whose handlers must be idempotent."""

    def __init__(
        self,
        store: ExperimentStore,
        investigation_service: InvestigationService,
        event_publisher: Any | None = None,
    ):
        self.store = store
        self.investigation_service = investigation_service
        self.event_publisher = event_publisher

    def dispatch_pending(self, *, aggregate_id: str | None = None, limit: int = 20) -> int:
        self.recover_stale_claims()
        published = 0
        while published < limit:
            with self.store.session_factory() as db:
                query = select(OutboxEventRecord.id).where(OutboxEventRecord.status == "pending")
                if aggregate_id is not None:
                    query = query.where(OutboxEventRecord.aggregate_id == aggregate_id)
                event_id = db.scalar(query.order_by(OutboxEventRecord.created_at).limit(1))
            if event_id is None:
                break
            event = self._claim(event_id)
            if event is None:
                continue
            try:
                self._handle(event)
                if self.event_publisher is not None:
                    for trace_event in self.store.list_investigation_events(event.aggregate_id):
                        self.event_publisher.publish(trace_event)
            except Exception as exc:
                with self.store.session_factory.begin() as db:
                    failed = db.get(OutboxEventRecord, event.id)
                    if failed is not None:
                        failed.status = "pending"
                        failed.last_error = str(exc)[:1000]
                        failed.locked_at = None
                raise
            with self.store.session_factory.begin() as db:
                completed = db.get(OutboxEventRecord, event.id)
                if completed is not None:
                    completed.status = "published"
                    completed.published_at = utc_now()
                    completed.locked_at = None
                    completed.last_error = ""
            published += 1
        return published

    def recover_stale_claims(self, *, lease_seconds: int = 60) -> int:
        threshold = utc_now() - timedelta(seconds=lease_seconds)
        with self.store.session_factory.begin() as db:
            stale = list(
                db.scalars(
                    select(OutboxEventRecord).where(
                        OutboxEventRecord.status == "processing",
                        or_(OutboxEventRecord.locked_at.is_(None), OutboxEventRecord.locked_at < threshold),
                    )
                )
            )
            for event in stale:
                event.status = "pending"
                event.locked_at = None
            return len(stale)

    def _claim(self, event_id: str) -> OutboxEventRecord | None:
        with self.store.session_factory.begin() as db:
            claimed_at = utc_now()
            result = db.execute(
                update(OutboxEventRecord)
                .where(
                    OutboxEventRecord.id == event_id,
                    OutboxEventRecord.status == "pending",
                )
                .values(
                    status="processing",
                    attempts=OutboxEventRecord.attempts + 1,
                    locked_at=claimed_at,
                )
            )
            if result.rowcount != 1:
                return None
            event = db.get(OutboxEventRecord, event_id)
            assert event is not None
            db.expunge(event)
            return event

    def _handle(self, event: OutboxEventRecord) -> None:
        if event.event_type == "investigation.requested":
            self.investigation_service.run_if_needed(event.aggregate_id)
            return
        if event.event_type == "action.execution_requested":
            self.investigation_service.execute_approved_action(str(event.payload["approval_id"]))
            return
        if event.event_type == "memory.index_requested":
            self.investigation_service.memory_repository.index_memory(
                str(event.payload["memory_id"]),
                revision=int(event.payload["revision"]),
            )
            return
        raise ValueError(f"No outbox handler registered for {event.event_type}")
