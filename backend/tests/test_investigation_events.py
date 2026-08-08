from __future__ import annotations

import json
from pathlib import Path

import httpx
import pytest
from sqlalchemy import func, select

from app.experiment_main import create_experiment_app
from app.experiment_store import InvestigationEventRecord, InvestigationStepRecord, OutboxEventRecord


pytestmark = pytest.mark.anyio


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


def make_app(tmp_path: Path):
    return create_experiment_app(
        database_url=f"sqlite:///{(tmp_path / 'events.db').as_posix()}",
        jwt_secret="test-secret-with-at-least-thirty-two-bytes",
        demo_mode=True,
        agent_policy="heuristic",
    )


async def token(client: httpx.AsyncClient) -> str:
    response = await client.post(
        "/api/v1/auth/login",
        json={"email": "analyst@demo.local", "password": "demo123"},
    )
    return response.json()["access_token"]


def parse_sse(body: str) -> list[dict]:
    events = []
    for block in body.strip().split("\n\n"):
        if not block:
            continue
        fields = dict(line.split(": ", 1) for line in block.splitlines())
        events.append(
            {
                "id": int(fields["id"]),
                "event": fields["event"],
                "data": json.loads(fields["data"]),
            }
        )
    return events


async def test_outbox_dispatch_persists_trace_and_sse_resumes_after_cursor(tmp_path: Path) -> None:
    app = make_app(tmp_path)
    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
            access_token = await token(client)
            headers = {"Authorization": f"Bearer {access_token}"}
            alerts = await client.get("/api/v1/alerts", headers=headers)
            started = await client.post(
                f"/api/v1/alerts/{alerts.json()[0]['id']}/investigations",
                headers={**headers, "Idempotency-Key": "trace-flow"},
            )
            investigation_id = started.json()["id"]
            stream = await client.get(f"/api/v1/investigations/{investigation_id}/events", headers=headers)
            first_events = parse_sse(stream.text)
            resumed = await client.get(
                f"/api/v1/investigations/{investigation_id}/events",
                headers={**headers, "Last-Event-ID": str(first_events[0]["id"])},
            )
            resumed_events = parse_sse(resumed.text)

        with app.state.store.session_factory() as db:
            outbox = db.scalar(select(OutboxEventRecord))

    assert stream.headers["content-type"].startswith("text/event-stream")
    assert [item["event"] for item in first_events][:2] == ["investigation.started", "tool.completed"]
    assert first_events[-1]["event"] == "investigation.completed"
    assert [item["id"] for item in resumed_events] == [item["id"] for item in first_events[1:]]
    assert outbox.status == "published"


async def test_retrying_published_work_is_idempotent(tmp_path: Path) -> None:
    app = make_app(tmp_path)
    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
            access_token = await token(client)
            headers = {"Authorization": f"Bearer {access_token}"}
            alerts = await client.get("/api/v1/alerts", headers=headers)
            started = await client.post(
                f"/api/v1/alerts/{alerts.json()[0]['id']}/investigations",
                headers={**headers, "Idempotency-Key": "retry-trace-flow"},
            )
            investigation_id = started.json()["id"]

        with app.state.store.session_factory.begin() as db:
            outbox = db.scalar(select(OutboxEventRecord))
            outbox.status = "pending"
        app.state.outbox_dispatcher.dispatch_pending()
        with app.state.store.session_factory() as db:
            step_count = db.scalar(
                select(func.count()).select_from(InvestigationStepRecord).where(
                    InvestigationStepRecord.investigation_id == investigation_id
                )
            )
            event_count = db.scalar(
                select(func.count()).select_from(InvestigationEventRecord).where(
                    InvestigationEventRecord.investigation_id == investigation_id
                )
            )

    assert step_count == len(started.json()["steps"])
    assert event_count == step_count + 2
