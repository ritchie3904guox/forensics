from __future__ import annotations

from app.experiment_config import settings
from app.experiment_main import create_experiment_app


app = create_experiment_app(
    database_url=settings.database_url,
    jwt_secret=settings.jwt_secret,
    demo_mode=settings.demo_mode,
)
