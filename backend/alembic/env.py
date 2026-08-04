from __future__ import annotations

from logging.config import fileConfig
import os

from alembic import context
from sqlalchemy import engine_from_config, pool

from app.experiment_store import ExperimentBase


config = context.config
if config.config_file_name is not None:
    fileConfig(config.config_file_name)

target_metadata = ExperimentBase.metadata


def resolve_database_url() -> str:
    configured_url = config.get_main_option("sqlalchemy.url")
    environment_url = os.getenv("DATABASE_URL")
    if environment_url and configured_url == "sqlite:///./experiment_ops.db":
        config.set_main_option("sqlalchemy.url", environment_url.replace("%", "%%"))
        return environment_url
    return configured_url


database_url = resolve_database_url()


def run_migrations_offline() -> None:
    context.configure(
        url=database_url,
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
        compare_type=True,
    )
    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    connectable = engine_from_config(
        config.get_section(config.config_ini_section, {}),
        prefix="sqlalchemy.",
        poolclass=pool.NullPool,
    )
    with connectable.connect() as connection:
        context.configure(connection=connection, target_metadata=target_metadata, compare_type=True)
        with context.begin_transaction():
            context.run_migrations()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
