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
    runbook_reranker_enabled=settings.runbook_reranker_enabled,
    runbook_reranker_model=settings.runbook_reranker_model,
    runbook_reranker_model_dir=settings.runbook_reranker_model_dir,
    runbook_reranker_device=settings.runbook_reranker_device,
    runbook_reranker_batch_size=settings.runbook_reranker_batch_size,
    runbook_reranker_max_length=settings.runbook_reranker_max_length,
    runbook_rerank_top_k=settings.runbook_rerank_top_k,
    runbook_rerank_min_margin=settings.runbook_rerank_min_margin,
    runbook_reranker_fail_open=settings.runbook_reranker_fail_open,
    memory_collection=settings.memory_collection,
    memory_dense_model=settings.memory_dense_model,
    memory_dense_dimension=settings.memory_dense_dimension,
)
