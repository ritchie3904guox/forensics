from __future__ import annotations

from pathlib import Path

import httpx
import pytest
from sqlalchemy import func, select

from app.experiment_main import create_experiment_app
from app.experiment_store import (
    ActionExecutionRecord,
    AlertRecord,
    ApprovalRequestRecord,
    ContextSnapshotRecord,
    ScenarioTruthRecord,
)
from app.model_backend import ModelStructureError, ModelTrace


pytestmark = pytest.mark.anyio


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


def make_app(tmp_path: Path):
    return create_experiment_app(
        database_url=f"sqlite:///{(tmp_path / 'experiment_ops.db').as_posix()}",
        jwt_secret="test-secret-with-at-least-thirty-two-bytes",
        demo_mode=True,
        agent_policy="heuristic",
    )


def make_iql_fallback_app(tmp_path: Path):
    return create_experiment_app(
        database_url=f"sqlite:///{(tmp_path / 'experiment_ops_iql.db').as_posix()}",
        jwt_secret="test-secret-with-at-least-thirty-two-bytes",
        demo_mode=True,
        agent_policy="iql",
        iql_checkpoint=tmp_path / "missing-policy.pt",
    )


async def login(client: httpx.AsyncClient, email: str) -> str:
    response = await client.post("/api/v1/auth/login", json={"email": email, "password": "demo123"})
    assert response.status_code == 200
    return response.json()["access_token"]


def bearer(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def alert_for_root_cause(app, root_cause: str) -> str:
    with app.state.store.session_factory() as db:
        return db.scalar(
            select(AlertRecord.id)
            .join(ScenarioTruthRecord, ScenarioTruthRecord.experiment_id == AlertRecord.experiment_id)
            .where(ScenarioTruthRecord.root_cause == root_cause)
        )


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
    assert first.json()["status"] == "completed"
    assert first.json()["steps"]
    assert first.json()["evidence"]


async def test_required_llm_failure_persists_needs_human_without_fallback(tmp_path: Path) -> None:
    class FailingBackend:
        def complete_json(self, request):
            raise ModelStructureError(
                "Model response failed structured validation after one repair",
                trace=ModelTrace(
                    trace_id=request.trace_id,
                    provider="deepseek",
                    model="deepseek-chat",
                    attempt_count=2,
                    repair_attempted=True,
                    error_type="structure",
                ),
            )

    app = create_experiment_app(
        database_url=f"sqlite:///{(tmp_path / 'llm-needs-human.db').as_posix()}",
        jwt_secret="test-secret-with-at-least-thirty-two-bytes",
        demo_mode=True,
        agent_policy="llm",
        llm_api_key="test-key",
        model_backend=FailingBackend(),
    )
    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
            token = await login(client, "analyst@demo.local")
            alerts = await client.get("/api/v1/alerts", headers=bearer(token))
            response = await client.post(
                f"/api/v1/alerts/{alerts.json()[0]['id']}/investigations",
                headers={**bearer(token), "Idempotency-Key": "required-llm-failure"},
            )

    assert response.status_code == 202
    assert response.json()["status"] == "needs_human"
    assert response.json()["policy"] == "llm"
    assert response.json()["policy_used"] == "llm"
    assert response.json()["root_cause"] == ""
    assert [step["action"] for step in response.json()["steps"]] == [
        "get_experiment_summary",
        "check_sample_ratio",
    ]
    assert [item["id"].rsplit("_", 2)[-2:] for item in response.json()["evidence"]] == [
        ["ev", "1"],
        ["ev", "2"],
    ]
    with app.state.store.session_factory() as db:
        assert db.query(ContextSnapshotRecord).count() == 1


async def test_risky_diagnosis_is_persisted_and_requires_approval(tmp_path: Path) -> None:
    app = make_app(tmp_path)
    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
            token = await login(client, "analyst@demo.local")
            alert_id = alert_for_root_cause(app, "android_payment_regression")
            response = await client.post(
                f"/api/v1/alerts/{alert_id}/investigations",
                headers={**bearer(token), "Idempotency-Key": "android-diagnosis"},
            )

        with app.state.store.session_factory() as db:
            execution_count = db.scalar(select(func.count()).select_from(ActionExecutionRecord))

    payload = response.json()
    assert response.status_code == 202
    assert payload["status"] == "awaiting_approval"
    assert payload["root_cause"] == "android_payment_regression"
    assert payload["action_executed"] is False
    assert payload["approval"]["action"] == "rollback_release"
    assert payload["approval"]["status"] == "pending"
    assert execution_count == 0
    assert {item["evidence_type"] for item in payload["evidence"]} >= {"metric", "release"}
    assert [item["sequence"] for item in payload["steps"]] == list(range(1, len(payload["steps"]) + 1))


async def test_only_approver_can_execute_action_and_retries_are_idempotent(tmp_path: Path) -> None:
    app = make_app(tmp_path)
    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
            analyst = await login(client, "analyst@demo.local")
            alert_id = alert_for_root_cause(app, "android_payment_regression")
            started = await client.post(
                f"/api/v1/alerts/{alert_id}/investigations",
                headers={**bearer(analyst), "Idempotency-Key": "approval-flow"},
            )
            approval_id = started.json()["approval"]["id"]
            payload = {
                "decision": "approved",
                "comment": "Rollback in synthetic gateway",
                "expected_version": started.json()["version"],
            }
            forbidden = await client.post(
                f"/api/v1/approvals/{approval_id}/decision",
                json=payload,
                headers={**bearer(analyst), "Idempotency-Key": "approve-once"},
            )
            approver = await login(client, "approver@demo.local")
            headers = {**bearer(approver), "Idempotency-Key": "approve-once"}
            first = await client.post(f"/api/v1/approvals/{approval_id}/decision", json=payload, headers=headers)
            second = await client.post(f"/api/v1/approvals/{approval_id}/decision", json=payload, headers=headers)
            detail = await client.get(
                f"/api/v1/investigations/{started.json()['id']}",
                headers=bearer(approver),
            )

        with app.state.store.session_factory() as db:
            execution_count = db.scalar(select(func.count()).select_from(ActionExecutionRecord))
            approval = db.get(ApprovalRequestRecord, approval_id)

    assert forbidden.status_code == 403
    assert first.status_code == 200
    assert second.status_code == 200
    assert first.json()["id"] == second.json()["id"]
    assert detail.json()["status"] == "completed"
    assert detail.json()["action_executed"] is True
    assert detail.json()["approval"]["status"] == "executed"
    assert detail.json()["recovery_verified"] is True
    assert execution_count == 1
    assert approval.status == "executed"


async def test_approval_rejects_stale_investigation_version_without_execution(tmp_path: Path) -> None:
    app = make_app(tmp_path)
    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
            analyst = await login(client, "analyst@demo.local")
            alert_id = alert_for_root_cause(app, "inventory_depletion")
            started = await client.post(
                f"/api/v1/alerts/{alert_id}/investigations",
                headers={**bearer(analyst), "Idempotency-Key": "stale-version-flow"},
            )
            approver = await login(client, "approver@demo.local")
            response = await client.post(
                f"/api/v1/approvals/{started.json()['approval']['id']}/decision",
                json={"decision": "approved", "expected_version": started.json()["version"] - 1},
                headers={**bearer(approver), "Idempotency-Key": "stale-version-decision"},
            )

        with app.state.store.session_factory() as db:
            execution_count = db.scalar(select(func.count()).select_from(ActionExecutionRecord))

    assert response.status_code == 409
    assert execution_count == 0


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


async def test_configured_policy_degradation_is_persisted_and_traced(tmp_path: Path) -> None:
    app = make_iql_fallback_app(tmp_path)
    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
            analyst = await login(client, "analyst@demo.local")
            alerts = await client.get("/api/v1/alerts", headers=bearer(analyst))
            response = await client.post(
                f"/api/v1/alerts/{alerts.json()[0]['id']}/investigations",
                headers={**bearer(analyst), "Idempotency-Key": "iql-fallback"},
            )
            events = await client.get(
                f"/api/v1/investigations/{response.json()['id']}/events",
                headers=bearer(analyst),
            )

    assert response.json()["policy"] == "iql"
    assert response.json()["policy_used"] == "heuristic"
    assert response.json()["degraded"] is True
    assert "policy.degraded" in events.text


async def test_evaluation_api_returns_raw_baselines_and_confidence_intervals(tmp_path: Path) -> None:
    app = make_app(tmp_path)
    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
            operator = await login(client, "operator@demo.local")
            response = await client.get("/api/v1/evaluations", headers=bearer(operator))

    assert response.status_code == 200
    evaluation = response.json()[0]
    assert evaluation["synthetic_data"] is True
    assert evaluation["split"] == "test"
    assert evaluation["episodes"] == 100
    assert set(evaluation["metrics"]) == {"random", "checklist", "heuristic", "iql"}
    assert all("success_rate_ci_low" in item for item in evaluation["metrics"].values())
    assert "superiority_claim" in evaluation
