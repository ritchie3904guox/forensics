from __future__ import annotations

from typing import Any

from app.event_stream import RedisInvestigationEventStream
from app.experiment_store import ExperimentStore
from app.incident_memory import IncidentMemoryIndex
from app.investigation_service import InvestigationService
from app.knowledge_retrieval import deterministic_dense_encoder, overlap_reranker
from app.memory_index import QdrantIncidentMemoryIndex
from app.outbox import OutboxDispatcher
from app.persistent_memory import PersistentIncidentMemoryRepository
from app.policy_runtime import InvestigationPolicyRouter
from app.runbook_index import BgeM3DenseEncoder, BgeRunbookReranker, QdrantRunbookIndex, qdrant_client


class CeleryOutboxJobQueue:
    """API-side producer that sends only a task name, never runtime secrets."""

    def __init__(self, broker_url: str):
        self.broker_url = broker_url
        self.celery_app: Any | None = None

    def enqueue(self) -> None:
        if self.celery_app is None:
            self.celery_app = build_celery_app(self.broker_url)
        self.celery_app.send_task("forensics.dispatch_outbox", args=(), kwargs={})


def build_celery_app(broker_url: str, result_backend: str | None = None):
    from celery import Celery

    celery_app = Celery("forensics", broker=broker_url, backend=result_backend)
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
    demo_mode: bool = True,
    llm_api_key: str = "",
    llm_api_base: str = "https://api.deepseek.com",
    llm_model: str = "deepseek-chat",
    llm_provider: str = "deepseek",
    llm_timeout_seconds: float = 20.0,
    llm_max_transport_retries: int = 2,
    qdrant_url: str = "http://qdrant:6333",
    runbook_alias: str = "forensics_runbooks",
    runbook_dense_model: str = "BAAI/bge-m3",
    runbook_dense_dimension: int = 1024,
    memory_collection: str = "forensics_memories",
    memory_dense_model: str = "BAAI/bge-m3",
    memory_dense_dimension: int = 1024,
):
    @celery_app.task(
        name="forensics.dispatch_outbox",
        autoretry_for=(Exception,),
        retry_backoff=True,
        retry_jitter=True,
        max_retries=5,
    )
    def dispatch_outbox() -> int:
        store = ExperimentStore(database_url)
        memory_index = (
            IncidentMemoryIndex(
                dense_encoder=deterministic_dense_encoder,
                reranker=lambda prompt, memories: overlap_reranker(
                    prompt,
                    [item.text for item in memories],
                ),
            )
            if demo_mode
            else QdrantIncidentMemoryIndex(
                client=qdrant_client(qdrant_url),
                collection_name=memory_collection,
                dense_encoder=BgeM3DenseEncoder(
                    model_name=memory_dense_model,
                    dimension=memory_dense_dimension,
                ),
                reranker=lambda prompt, memories: overlap_reranker(
                    prompt,
                    [item.text for item in memories],
                ),
            )
        )
        service = InvestigationService(
            store,
            memory_repository=PersistentIncidentMemoryRepository(store, index=memory_index),
            policy_router=InvestigationPolicyRouter(
                llm_api_key=llm_api_key,
                llm_api_base=llm_api_base,
                llm_model=llm_model,
                llm_provider=llm_provider,
                llm_timeout_seconds=llm_timeout_seconds,
                llm_max_transport_retries=llm_max_transport_retries,
                knowledge_index=(
                    None
                    if demo_mode
                    else QdrantRunbookIndex(
                        client=qdrant_client(qdrant_url),
                        alias=runbook_alias,
                        dense_encoder=BgeM3DenseEncoder(
                            model_name=runbook_dense_model,
                            dimension=runbook_dense_dimension,
                        ),
                        reranker=BgeRunbookReranker(),
                    )
                ),
            ),
        )
        publisher = None
        if redis_url:
            from redis import Redis

            publisher = RedisInvestigationEventStream(Redis.from_url(redis_url))
        return OutboxDispatcher(store, service, publisher).dispatch_pending(limit=50)

    return dispatch_outbox
