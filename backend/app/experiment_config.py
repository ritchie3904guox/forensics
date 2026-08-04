from __future__ import annotations

import os
from pathlib import Path

from pydantic import BaseModel, Field


def env_bool(name: str, default: bool) -> bool:
    raw = os.getenv(name)
    if raw is None:
        return default
    return raw.lower() in {"1", "true", "yes", "on"}


class ExperimentOpsSettings(BaseModel):
    app_name: str = "experiment-ops-agent"
    app_version: str = os.getenv("APP_VERSION", "1.0.0")
    database_url: str = os.getenv("DATABASE_URL", "sqlite:///./experiment_ops.db")
    jwt_secret: str = Field(
        default=os.getenv("JWT_SECRET", "local-demo-secret-change-before-production-2026"),
        min_length=32,
    )
    demo_mode: bool = Field(default_factory=lambda: env_bool("DEMO_MODE", True))
    synthetic_seed_on_start: bool = Field(
        default_factory=lambda: env_bool("SYNTHETIC_SEED_ON_START", env_bool("DEMO_MODE", True))
    )
    agent_policy: str = os.getenv("AGENT_POLICY", "heuristic")
    iql_checkpoint: Path = Path(os.getenv("IQL_CHECKPOINT", "artifacts/iql/policy.pt"))
    redis_url: str = os.getenv("REDIS_URL", "redis://redis:6379/0")
    llm_api_key: str = os.getenv("LLM_API_KEY", "")
    llm_api_base: str = os.getenv("LLM_API_BASE", "https://api.deepseek.com")
    llm_model: str = os.getenv("LLM_MODEL", "deepseek-chat")


settings = ExperimentOpsSettings()
