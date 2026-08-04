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
    llm_api_key=settings.llm_api_key,
    llm_api_base=settings.llm_api_base,
    llm_model=settings.llm_model,
    redis_url=settings.redis_url,
)
