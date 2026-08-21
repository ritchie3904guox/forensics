from __future__ import annotations

import os
from pathlib import Path

from pydantic import BaseModel, Field


def env_bool(name: str, default: bool) -> bool:
    raw = os.getenv(name)
    if raw is None:
        return default
    return raw.lower() in {"1", "true", "yes", "on"}


class ForensicsSettings(BaseModel):
    app_name: str = "forensics"
    app_version: str = os.getenv("APP_VERSION", "1.0.0")
    database_url: str = os.getenv("DATABASE_URL", "sqlite:///./forensics.db")
    jwt_secret: str = Field(
        default=os.getenv("JWT_SECRET", "local-demo-secret-change-before-production-2026"),
        min_length=32,
    )
    demo_mode: bool = Field(default_factory=lambda: env_bool("DEMO_MODE", True))
    synthetic_seed_on_start: bool = Field(
        default_factory=lambda: env_bool("SYNTHETIC_SEED_ON_START", env_bool("DEMO_MODE", True))
    )
    agent_policy: str = os.getenv("AGENT_POLICY", "llm")
    iql_checkpoint: Path = Path(os.getenv("IQL_CHECKPOINT", "artifacts/iql/policy.pt"))
    redis_url: str = os.getenv("REDIS_URL", "redis://redis:6379/0")
    qdrant_url: str = os.getenv("QDRANT_URL", "http://qdrant:6333")
    runbook_alias: str = os.getenv("RUNBOOK_ALIAS", "forensics_runbooks")
    runbook_required: bool = Field(default_factory=lambda: env_bool("RUNBOOK_REQUIRED", True))
    runbook_dense_model: str = os.getenv("RUNBOOK_DENSE_MODEL", os.getenv("EMBEDDING_MODEL", "BAAI/bge-m3"))
    runbook_dense_dimension: int = int(
        os.getenv("RUNBOOK_DENSE_DIMENSION", os.getenv("EMBEDDING_DIMENSION", "1024"))
    )
    runbook_reranker_enabled: bool = Field(
        default_factory=lambda: env_bool("RUNBOOK_RERANKER_ENABLED", True)
    )
    runbook_reranker_model: str = os.getenv(
        "RUNBOOK_RERANKER_MODEL",
        os.getenv("RERANKER_MODEL", "BAAI/bge-reranker-base"),
    )
    runbook_reranker_model_dir: Path = Path(
        os.getenv("RUNBOOK_RERANKER_MODEL_DIR", os.getenv("RERANKER_MODEL_DIR", "/models"))
    )
    runbook_reranker_device: str = os.getenv(
        "RUNBOOK_RERANKER_DEVICE",
        os.getenv("RERANKER_DEVICE", "cpu"),
    )
    runbook_reranker_batch_size: int = int(os.getenv("RUNBOOK_RERANKER_BATCH_SIZE", "2"))
    runbook_reranker_max_length: int = int(os.getenv("RUNBOOK_RERANKER_MAX_LENGTH", "1024"))
    runbook_rerank_top_k: int = int(os.getenv("RUNBOOK_RERANK_TOP_K", "10"))
    runbook_rerank_min_margin: float = float(os.getenv("RUNBOOK_RERANK_MIN_MARGIN", "0.0"))
    runbook_reranker_fail_open: bool = Field(
        default_factory=lambda: env_bool("RUNBOOK_RERANKER_FAIL_OPEN", True)
    )
    memory_collection: str = os.getenv("MEMORY_COLLECTION", "forensics_memories")
    memory_dense_model: str = os.getenv("MEMORY_DENSE_MODEL", os.getenv("EMBEDDING_MODEL", "BAAI/bge-m3"))
    memory_dense_dimension: int = int(
        os.getenv("MEMORY_DENSE_DIMENSION", os.getenv("EMBEDDING_DIMENSION", "1024"))
    )
    llm_required: bool = Field(default_factory=lambda: env_bool("LLM_REQUIRED", True))
    llm_provider: str = os.getenv("LLM_PROVIDER", "deepseek")
    llm_api_key: str = os.getenv("LLM_API_KEY", "")
    llm_api_base: str = os.getenv("LLM_API_BASE", "https://api.deepseek.com")
    llm_model: str = os.getenv("LLM_MODEL", "deepseek-chat")
    llm_timeout_seconds: float = float(os.getenv("LLM_TIMEOUT_SECONDS", "20.0"))
    llm_max_transport_retries: int = int(os.getenv("LLM_MAX_TRANSPORT_RETRIES", "2"))


settings = ForensicsSettings()
