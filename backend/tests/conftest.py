from __future__ import annotations

from pathlib import Path

import pytest

from app.experiment_store import ExperimentStore


@pytest.fixture
def experiment_store(tmp_path: Path) -> ExperimentStore:
    store = ExperimentStore(f"sqlite+pysqlite:///{tmp_path / 'experimentops.db'}")
    store.init_schema()
    store.seed_synthetic_if_empty()
    return store
