from __future__ import annotations

from typing import Any

from app.event_stream import RedisInvestigationEventStream
from app.experiment_store import ExperimentStore
from app.investigation_service import InvestigationService
from app.outbox import OutboxDispatcher


def build_celery_app(broker_url: str, result_backend: str | None = None):
    from celery import Celery

    celery_app = Celery("experimentops", broker=broker_url, backend=result_backend)
    celery_app.conf.update(
        {
            "task_acks_late": True,
            "task_reject_on_worker_lost": True,
            "worker_prefetch_multiplier": 1,
            "task_serializer": "json",
            "result_serializer": "json",
            "accept_content": ["json"],
        }
    )
    return celery_app


def register_outbox_task(
    celery_app: Any,
    *,
    database_url: str,
    redis_url: str | None = None,
):
    @celery_app.task(
        name="experimentops.dispatch_outbox",
        autoretry_for=(Exception,),
        retry_backoff=True,
        retry_jitter=True,
        max_retries=5,
    )
    def dispatch_outbox() -> int:
        store = ExperimentStore(database_url)
        service = InvestigationService(store)
        publisher = None
        if redis_url:
            from redis import Redis

            publisher = RedisInvestigationEventStream(Redis.from_url(redis_url))
        return OutboxDispatcher(store, service, publisher).dispatch_pending(limit=50)

    return dispatch_outbox
