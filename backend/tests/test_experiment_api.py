from __future__ import annotations

from pathlib import Path

import httpx
import pytest

from app.experiment_main import create_experiment_app


pytestmark = pytest.mark.anyio


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


def make_app(tmp_path: Path):
    return create_experiment_app(
        database_url=f"sqlite:///{(tmp_path / 'experiment_ops.db').as_posix()}",
        jwt_secret="test-secret-with-at-least-thirty-two-bytes",
        demo_mode=True,
    )


async def login(client: httpx.AsyncClient, email: str) -> str:
    response = await client.post("/api/v1/auth/login", json={"email": email, "password": "demo123"})
    assert response.status_code == 200
    return response.json()["access_token"]


def bearer(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


async def test_login_and_authenticated_experiment_read(tmp_path: Path) -> None:
    app = make_app(tmp_path)
    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
            unauthenticated = await client.get("/api/v1/experiments")
            token = await login(client, "operator@demo.local")
            response = await client.get("/api/v1/experiments", headers=bearer(token))

    assert unauthenticated.status_code == 401
    assert response.status_code == 200
    assert len(response.json()) == 6
    assert {item["scenario_label"] for item in response.json()} == {"synthetic"}


async def test_investigation_creation_is_idempotent_for_analyst(tmp_path: Path) -> None:
    app = make_app(tmp_path)
    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
            token = await login(client, "analyst@demo.local")
            alerts = await client.get("/api/v1/alerts", headers=bearer(token))
            alert_id = alerts.json()[0]["id"]
            headers = {**bearer(token), "Idempotency-Key": "investigate-first-alert"}
            first = await client.post(f"/api/v1/alerts/{alert_id}/investigations", headers=headers)
            second = await client.post(f"/api/v1/alerts/{alert_id}/investigations", headers=headers)

    assert first.status_code == 202
    assert second.status_code == 202
    assert first.json()["id"] == second.json()["id"]
    assert first.json()["status"] == "pending"


async def test_operator_cannot_start_investigation(tmp_path: Path) -> None:
    app = make_app(tmp_path)
    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
            token = await login(client, "operator@demo.local")
            alerts = await client.get("/api/v1/alerts", headers=bearer(token))
            response = await client.post(
                f"/api/v1/alerts/{alerts.json()[0]['id']}/investigations",
                headers={**bearer(token), "Idempotency-Key": "forbidden"},
            )

    assert response.status_code == 403
    assert response.json()["code"] == "forbidden"
    assert response.json()["trace_id"]


async def test_demo_reset_requires_approver(tmp_path: Path) -> None:
    app = make_app(tmp_path)
    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
            analyst = await login(client, "analyst@demo.local")
            forbidden = await client.post("/api/v1/demo/reset", headers=bearer(analyst))
            approver = await login(client, "approver@demo.local")
            reset = await client.post("/api/v1/demo/reset", headers=bearer(approver))

    assert forbidden.status_code == 403
    assert reset.status_code == 200
    assert reset.json() == {"status": "reset", "experiments": 6}
