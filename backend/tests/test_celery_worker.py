from __future__ import annotations

import sys
from types import SimpleNamespace

import pytest
from sqlalchemy import select

from app.celery_worker import CeleryOutboxJobQueue, build_celery_app, register_outbox_task
from app.experiment_store import OutboxEventRecord
from app.outbox import OutboxDispatcher


class FakeConfiguration(dict):
    def update(self, values):
        super().update(values)


class FakeCelery:
    def __init__(self, name, broker, backend):
        self.name = name
        self.broker = broker
        self.backend = backend
        self.conf = FakeConfiguration()
        self.task_options = {}
        self.sent = []

    def task(self, **options):
        self.task_options = options

        def decorator(function):
            return function

        return decorator

    def send_task(self, name, args, kwargs):
        self.sent.append((name, args, kwargs))


def test_celery_worker_uses_late_ack_and_rejects_work_on_worker_loss(monkeypatch) -> None:
    monkeypatch.setitem(sys.modules, "celery", SimpleNamespace(Celery=FakeCelery))

    celery_app = build_celery_app("redis://redis:6379/0", "redis://redis:6379/1")

    assert celery_app.name == "experimentops"
    assert celery_app.conf["task_acks_late"] is True
    assert celery_app.conf["task_reject_on_worker_lost"] is True
    assert celery_app.conf["worker_prefetch_multiplier"] == 1


def test_outbox_worker_retries_with_backoff_and_has_no_secret_task_arguments(monkeypatch) -> None:
    monkeypatch.setitem(sys.modules, "celery", SimpleNamespace(Celery=FakeCelery))
    celery_app = build_celery_app("redis://redis:6379/0", "redis://redis:6379/1")

    task = register_outbox_task(
        celery_app,
        database_url="sqlite:///worker.db",
        redis_url="redis://redis:6379/0",
    )

    assert celery_app.task_options["autoretry_for"] == (Exception,)
    assert celery_app.task_options["retry_backoff"] is True
    assert celery_app.task_options["retry_jitter"] is True
    assert celery_app.task_options["max_retries"] == 5
    assert task.__code__.co_argcount == 0


def test_api_queue_message_contains_no_database_or_model_credentials(monkeypatch) -> None:
    monkeypatch.setitem(sys.modules, "celery", SimpleNamespace(Celery=FakeCelery))
    queue = CeleryOutboxJobQueue("redis://redis:6379/0")

    queue.enqueue()

    assert queue.celery_app.sent == [("experimentops.dispatch_outbox", (), {})]


def test_worker_retry_reclaims_the_same_outbox_event(experiment_store) -> None:
    alert = experiment_store.list_alerts()[0]
    investigation = experiment_store.create_investigation(
        alert.id,
        "user_analyst",
        "worker-retry",
        "heuristic",
    )

    class FlakyService:
        def __init__(self):
            self.calls = 0

        def run_if_needed(self, investigation_id):
            assert investigation_id == investigation.id
            self.calls += 1
            if self.calls == 1:
                raise RuntimeError("temporary provider failure")

    service = FlakyService()
    dispatcher = OutboxDispatcher(experiment_store, service)

    with pytest.raises(RuntimeError, match="temporary provider failure"):
        dispatcher.dispatch_pending()
    assert dispatcher.dispatch_pending() == 1

    with experiment_store.session_factory() as db:
        event = db.scalar(select(OutboxEventRecord))
    assert event.status == "published"
    assert event.attempts == 2
    assert service.calls == 2
