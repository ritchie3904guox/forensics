from __future__ import annotations

import os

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
    demo_mode: bool = env_bool("DEMO_MODE", True)
    agent_policy: str = os.getenv("AGENT_POLICY", "heuristic")
    redis_url: str = os.getenv("REDIS_URL", "redis://redis:6379/0")


settings = ExperimentOpsSettings()
