from __future__ import annotations

from app.celery_worker import build_celery_app, register_outbox_task
from app.experiment_config import settings


celery_app = build_celery_app(settings.redis_url, settings.redis_url.replace("/0", "/1"))
dispatch_outbox = register_outbox_task(
    celery_app,
    database_url=settings.database_url,
    redis_url=settings.redis_url,
)
