from __future__ import annotations

from pathlib import Path

import httpx
import pytest
from sqlalchemy import func, select

from app.experiment_config import ExperimentOpsSettings
from app.experiment_main import create_experiment_app
from app.experiment_store import ExperimentRecord, ExperimentStore, UserRecord


pytestmark = pytest.mark.anyio


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


def make_app(tmp_path: Path, *, seed_synthetic_data: bool):
    return create_experiment_app(
        database_url=f"sqlite:///{(tmp_path / 'startup.db').as_posix()}",
        jwt_secret="test-secret-with-at-least-thirty-two-bytes",
        demo_mode=False,
        synthetic_seed_on_start=seed_synthetic_data,
        auto_create_schema=True,
    )


def test_seed_setting_defaults_to_demo_mode(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DEMO_MODE", "false")
    monkeypatch.delenv("SYNTHETIC_SEED_ON_START", raising=False)
    non_demo = ExperimentOpsSettings()
    monkeypatch.setenv("SYNTHETIC_SEED_ON_START", "true")
    production_demo = ExperimentOpsSettings()

    assert non_demo.demo_mode is False
    assert non_demo.synthetic_seed_on_start is False
    assert production_demo.demo_mode is False
    assert production_demo.synthetic_seed_on_start is True


async def test_non_demo_startup_does_not_seed_without_explicit_flag(tmp_path: Path) -> None:
    app = make_app(tmp_path, seed_synthetic_data=False)

    async with app.router.lifespan_context(app):
        with app.state.store.session_factory() as db:
            experiment_count = db.scalar(select(func.count()).select_from(ExperimentRecord))
            user_count = db.scalar(select(func.count()).select_from(UserRecord))

    assert experiment_count == 0
    assert user_count == 0


async def test_non_demo_can_seed_synthetic_data_without_enabling_reset(tmp_path: Path) -> None:
    app = make_app(tmp_path, seed_synthetic_data=True)

    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
            login = await client.post(
                "/api/v1/auth/login",
                json={"email": "approver@demo.local", "password": "demo123"},
            )
            token = login.json()["access_token"]
            reset = await client.post(
                "/api/v1/demo/reset",
                headers={"Authorization": f"Bearer {token}"},
            )

        with app.state.store.session_factory() as db:
            experiment_count = db.scalar(select(func.count()).select_from(ExperimentRecord))

    assert login.status_code == 200
    assert experiment_count == 6
    assert reset.status_code == 404
    assert reset.json()["message"] == "Demo reset is disabled"


def test_synthetic_seed_is_non_destructive_when_other_data_exists(tmp_path: Path) -> None:
    store = ExperimentStore(f"sqlite:///{(tmp_path / 'non-destructive.db').as_posix()}")
    store.init_schema()
    with store.session_factory.begin() as db:
        db.add(
            UserRecord(
                id="user_existing",
                email="existing@example.com",
                display_name="Existing User",
                role="operator",
                password_hash=store.password_hash.hash("existing-password"),
            )
        )

    assert store.seed_synthetic_if_empty() == 6

    with store.session_factory() as db:
        users = set(db.scalars(select(UserRecord.email)))
        experiment_count = db.scalar(select(func.count()).select_from(ExperimentRecord))

    assert "existing@example.com" in users
    assert users >= {
        "operator@demo.local",
        "analyst@demo.local",
        "approver@demo.local",
    }
    assert experiment_count == 6


def test_repeated_synthetic_seed_does_not_overwrite_existing_experiments(tmp_path: Path) -> None:
    store = ExperimentStore(f"sqlite:///{(tmp_path / 'idempotent-seed.db').as_posix()}")
    store.init_schema()
    assert store.seed_synthetic_if_empty() == 6
    with store.session_factory.begin() as db:
        experiment = db.scalar(select(ExperimentRecord).order_by(ExperimentRecord.id))
        experiment.name = "Preserved deployment state"

    assert store.seed_synthetic_if_empty() == 6

    with store.session_factory() as db:
        preserved = db.scalar(
            select(ExperimentRecord).where(ExperimentRecord.name == "Preserved deployment state")
        )
    assert preserved is not None
