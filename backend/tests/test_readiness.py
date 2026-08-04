from __future__ import annotations

from pathlib import Path

import httpx
import pytest

from app.experiment_main import create_experiment_app
from app.experiment_store import ExperimentStore
from app.readiness import ReadinessProbe, ReadinessReport


pytestmark = pytest.mark.anyio


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


class FakeRedis:
    def __init__(self, *, available: bool):
        self.available = available
        self.closed = False

    def ping(self) -> bool:
        if not self.available:
            raise ConnectionError("broker unavailable")
        return True

    def close(self) -> None:
        self.closed = True


class StaticProbe:
    def __init__(self, report: ReadinessReport):
        self.report = report

    def check(self) -> ReadinessReport:
        return self.report


def test_demo_readiness_requires_database_but_not_queue(tmp_path: Path) -> None:
    store = ExperimentStore(f"sqlite:///{(tmp_path / 'ready.db').as_posix()}")
    store.init_schema()
    probe = ReadinessProbe(store, redis_url="", require_queue=False)

    report = probe.check()

    assert report.ready is True
    assert report.checks == {"database": "ready", "queue": "not_required"}


def test_non_demo_readiness_checks_and_closes_queue_client(tmp_path: Path) -> None:
    store = ExperimentStore(f"sqlite:///{(tmp_path / 'queue-ready.db').as_posix()}")
    store.init_schema()
    client = FakeRedis(available=True)
    probe = ReadinessProbe(
        store,
        redis_url="redis://queue.test:6379/0",
        require_queue=True,
        redis_factory=lambda **_: client,
    )

    report = probe.check()

    assert report.ready is True
    assert report.checks == {"database": "ready", "queue": "ready"}
    assert client.closed is True


def test_non_demo_readiness_reports_queue_failure_without_error_details(tmp_path: Path) -> None:
    store = ExperimentStore(f"sqlite:///{(tmp_path / 'queue-down.db').as_posix()}")
    store.init_schema()
    probe = ReadinessProbe(
        store,
        redis_url="redis://secret-user:secret-password@queue.test:6379/0",
        require_queue=True,
        redis_factory=lambda **_: FakeRedis(available=False),
    )

    report = probe.check()

    assert report.ready is False
    assert report.checks == {"database": "ready", "queue": "unavailable"}
    assert "secret" not in str(report)


async def test_readyz_returns_503_with_trace_when_required_dependency_is_down(tmp_path: Path) -> None:
    probe = StaticProbe(ReadinessReport(ready=False, checks={"database": "ready", "queue": "unavailable"}))
    app = create_experiment_app(
        database_url=f"sqlite:///{(tmp_path / 'endpoint.db').as_posix()}",
        jwt_secret="test-secret-with-at-least-thirty-two-bytes",
        demo_mode=True,
        readiness_probe=probe,
    )

    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
            liveness = await client.get("/healthz")
            readiness = await client.get("/readyz", headers={"X-Trace-ID": "trace_ready_down"})

    assert liveness.status_code == 200
    assert readiness.status_code == 503
    assert readiness.json() == {
        "status": "not_ready",
        "service": "experiment-ops-agent",
        "checks": {"database": "ready", "queue": "unavailable"},
        "trace_id": "trace_ready_down",
    }
    assert readiness.headers["X-Trace-ID"] == "trace_ready_down"


async def test_readyz_returns_200_when_all_required_dependencies_are_ready(tmp_path: Path) -> None:
    probe = StaticProbe(ReadinessReport(ready=True, checks={"database": "ready", "queue": "not_required"}))
    app = create_experiment_app(
        database_url=f"sqlite:///{(tmp_path / 'endpoint-ready.db').as_posix()}",
        jwt_secret="test-secret-with-at-least-thirty-two-bytes",
        demo_mode=True,
        readiness_probe=probe,
    )

    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
            readiness = await client.get("/readyz")

    assert readiness.status_code == 200
    assert readiness.json()["status"] == "ready"
    assert readiness.json()["checks"] == {"database": "ready", "queue": "not_required"}
