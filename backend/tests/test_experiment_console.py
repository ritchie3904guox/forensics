from __future__ import annotations

from pathlib import Path

import httpx
import pytest

from app.experiment_main import create_experiment_app


pytestmark = pytest.mark.anyio


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


async def test_console_root_exposes_real_experiment_workflow(tmp_path: Path) -> None:
    app = create_experiment_app(
        database_url=f"sqlite:///{(tmp_path / 'console.db').as_posix()}",
        jwt_secret="test-secret-with-at-least-thirty-two-bytes",
        demo_mode=True,
    )
    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
            response = await client.get("/")
            script = await client.get("/static/experimentops.js")

    assert response.status_code == 200
    assert "ExperimentOps" in response.text
    assert "合成数据" in response.text
    assert 'id="experiment-list"' in response.text
    assert 'id="investigation-trace"' in response.text
    assert 'id="approval-panel"' in response.text
    assert 'id="evaluation-list"' in response.text
    assert 'id="hypothesis-list"' in response.text
    assert 'id="model-decision-list"' in response.text
    assert 'id="tool-fact-list"' in response.text
    assert 'id="memory-list"' in response.text
    assert 'id="runbook-list"' in response.text
    assert script.status_code == 200
    assert "/api/v1/alerts" in script.text
    assert "/investigations" in script.text
    assert "/decision" in script.text
    assert "/api/v1/evaluations" in script.text
    assert "Last-Event-ID" in script.text
    assert "getReader()" in script.text
    assert "knowledge_versions" in script.text


async def test_removed_research_copilot_routes_are_not_exposed(tmp_path: Path) -> None:
    app = create_experiment_app(
        database_url=f"sqlite:///{(tmp_path / 'removed.db').as_posix()}",
        jwt_secret="test-secret-with-at-least-thirty-two-bytes",
        demo_mode=True,
    )
    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
            projects = await client.get("/api/v1/projects")
            sessions = await client.get("/api/v1/sessions")

    assert projects.status_code == 404
    assert sessions.status_code == 404
