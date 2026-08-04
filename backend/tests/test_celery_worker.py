from __future__ import annotations

import sys
from types import SimpleNamespace

from app.celery_worker import build_celery_app


class FakeConfiguration(dict):
    def update(self, values):
        super().update(values)


class FakeCelery:
    def __init__(self, name, broker, backend):
        self.name = name
        self.broker = broker
        self.backend = backend
        self.conf = FakeConfiguration()


def test_celery_worker_uses_late_ack_and_rejects_work_on_worker_loss(monkeypatch) -> None:
    monkeypatch.setitem(sys.modules, "celery", SimpleNamespace(Celery=FakeCelery))

    celery_app = build_celery_app("redis://redis:6379/0", "redis://redis:6379/1")

    assert celery_app.name == "experimentops"
    assert celery_app.conf["task_acks_late"] is True
    assert celery_app.conf["task_reject_on_worker_lost"] is True
    assert celery_app.conf["worker_prefetch_multiplier"] == 1
