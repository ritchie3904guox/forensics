from __future__ import annotations

from app.experiment_config import settings
from app.experiment_main import create_experiment_app


app = create_experiment_app(
    database_url=settings.database_url,
    jwt_secret=settings.jwt_secret,
    demo_mode=settings.demo_mode,
    synthetic_seed_on_start=settings.synthetic_seed_on_start,
    agent_policy=settings.agent_policy,
    iql_checkpoint=settings.iql_checkpoint,
    llm_required=settings.llm_required,
    llm_provider=settings.llm_provider,
    llm_api_key=settings.llm_api_key,
    llm_api_base=settings.llm_api_base,
    llm_model=settings.llm_model,
    llm_timeout_seconds=settings.llm_timeout_seconds,
    llm_max_transport_retries=settings.llm_max_transport_retries,
    redis_url=settings.redis_url,
    qdrant_url=settings.qdrant_url,
    runbook_alias=settings.runbook_alias,
    runbook_required=settings.runbook_required,
    runbook_dense_model=settings.runbook_dense_model,
    runbook_dense_dimension=settings.runbook_dense_dimension,
    memory_collection=settings.memory_collection,
    memory_dense_model=settings.memory_dense_model,
    memory_dense_dimension=settings.memory_dense_dimension,
)
