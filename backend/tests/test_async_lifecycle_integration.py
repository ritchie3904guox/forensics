from __future__ import annotations

import json
from pathlib import Path

import httpx
import pytest
from sqlalchemy import func, select

from app.adaptive_orchestrator import FinalizerDecision, HypothesisUpdate, PlannerDecision, PlannerToolCall
from app.experiment_main import create_experiment_app
from app.experiment_store import ExperimentMetricWindowRecord
from app.model_backend import ModelResponse, ModelStructureError, ModelTrace


pytestmark = pytest.mark.anyio


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


class RecordingOutboxQueue:
    def __init__(self) -> None:
        self.calls = 0

    def enqueue(self) -> None:
        self.calls += 1


class ScriptedBackend:
    def __init__(self) -> None:
        self.calls = 0

    def complete_json(self, request):
        self.calls += 1
        if request.response_model is PlannerDecision and self.calls == 1:
            output = PlannerDecision(
                decision_type="call_tool",
                current_focus="Check the versioned runbook.",
                hypothesis_updates=[
                    HypothesisUpdate(
                        hypothesis_id="normal_variation",
                        status="active",
                        summary="The observed delta may be normal variation.",
                        evidence_ids=["ev_1"],
                    )
                ],
                tool_call=PlannerToolCall(
                    name="search_runbooks",
                    arguments={"query": "checkout conversion diagnosis", "limit": 2},
                    expected_signal="Versioned diagnostic guidance.",
                ),
                reason_summary="Retrieve governed guidance before finalization.",
            )
        elif request.response_model is PlannerDecision:
            output = PlannerDecision(
                decision_type="finalize",
                current_focus="Synthesize the observed normal variation.",
                hypothesis_updates=[
                    HypothesisUpdate(
                        hypothesis_id="normal_variation",
                        status="supported",
                        summary="Metrics and diagnostic guidance support continued observation.",
                        evidence_ids=["ev_1", "ev_3"],
                    )
                ],
                reason_summary="The evidence is sufficient for a bounded conclusion.",
            )
        else:
            output = FinalizerDecision(
                root_cause_code="normal_fluctuation",
                conclusion="No statistically actionable regression was established.",
                confidence=0.86,
                supporting_evidence_ids=["ev_1", "ev_2", "ev_3"],
                conflicting_evidence_ids=[],
                rejected_hypotheses=[],
                recommended_action="continue_observation",
                verification_plan="Continue monitoring the next metric window.",
            )
        return ModelResponse(
            output=output,
            usage={"prompt_tokens": 10, "completion_tokens": 5},
            trace=ModelTrace(
                trace_id=request.trace_id,
                provider="deepseek",
                model="deepseek-chat",
                attempt_count=1,
                request_ids=(f"request-{self.calls}",),
            ),
        )


async def _login(client: httpx.AsyncClient, role: str = "analyst") -> dict[str, str]:
    response = await client.post(
        "/api/v1/auth/login",
        json={"email": f"{role}@demo.local", "password": "demo123"},
    )
    return {"Authorization": f"Bearer {response.json()['access_token']}"}


def _app(tmp_path: Path, **kwargs):
    return create_experiment_app(
        database_url=f"sqlite:///{(tmp_path / 'async-lifecycle.db').as_posix()}",
        jwt_secret="test-secret-with-at-least-thirty-two-bytes",
        demo_mode=True,
        **kwargs,
    )


async def test_api_commits_outbox_then_returns_pending_before_worker_runs(tmp_path: Path) -> None:
    queue = RecordingOutboxQueue()
    app = _app(tmp_path, agent_policy="heuristic", outbox_job_queue=queue)
    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
            headers = await _login(client)
            alerts = await client.get("/api/v1/alerts", headers=headers)
            started = await client.post(
                f"/api/v1/alerts/{alerts.json()[0]['id']}/investigations",
                headers={**headers, "Idempotency-Key": "async-start"},
            )
            assert started.json()["status"] == "pending"
            assert started.json()["steps"] == []
            assert queue.calls == 1

            app.state.outbox_dispatcher.dispatch_pending()
            completed = await client.get(
                f"/api/v1/investigations/{started.json()['id']}",
                headers=headers,
            )

    payload = completed.json()
    assert payload["status"] == "completed"
    assert payload["reasoning_phase"] == "resolution"
    assert all(item["source_type"] == "tool" for item in payload["evidence"])
    assert all(item["action_name"] for item in payload["evidence"])


async def test_api_exposes_hypotheses_model_metadata_and_knowledge_versions_without_secrets(tmp_path: Path) -> None:
    secret = "secret-that-must-never-be-returned"
    app = _app(
        tmp_path,
        agent_policy="llm",
        llm_api_key=secret,
        model_backend=ScriptedBackend(),
    )
    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
            headers = await _login(client)
            alerts = await client.get("/api/v1/alerts", headers=headers)
            response = await client.post(
                f"/api/v1/alerts/{alerts.json()[0]['id']}/investigations",
                headers={**headers, "Idempotency-Key": "observable-llm"},
            )

    payload = response.json()
    assert payload["hypotheses"][0]["code"] == "normal_variation"
    assert payload["hypotheses"][0]["status"] == "supported"
    assert {item["provider"] for item in payload["model_decisions"]} == {"deepseek"}
    assert {item["model"] for item in payload["model_decisions"]} == {"deepseek-chat"}
    assert payload["knowledge_versions"]
    assert secret not in json.dumps(payload)


async def test_needs_human_has_dedicated_resumable_event_and_sanitized_reason(tmp_path: Path) -> None:
    secret = "secret-worker-key"

    class FailingBackend:
        def complete_json(self, request):
            raise ModelStructureError(
                f"provider rejected credentials {secret}",
                trace=ModelTrace(
                    trace_id=request.trace_id,
                    provider="deepseek",
                    model="deepseek-chat",
                    attempt_count=2,
                    repair_attempted=True,
                    error_type="structure",
                ),
            )

    app = _app(
        tmp_path,
        agent_policy="llm",
        llm_api_key=secret,
        model_backend=FailingBackend(),
    )
    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
            headers = await _login(client)
            alerts = await client.get("/api/v1/alerts", headers=headers)
            started = await client.post(
                f"/api/v1/alerts/{alerts.json()[0]['id']}/investigations",
                headers={**headers, "Idempotency-Key": "needs-human-event"},
            )
            stream = await client.get(
                f"/api/v1/investigations/{started.json()['id']}/events",
                headers=headers,
            )
            unauthorized = await client.get(
                f"/api/v1/investigations/{started.json()['id']}/events"
            )

    assert started.json()["status"] == "needs_human"
    assert started.json()["needs_human_reason"]
    assert started.json()["model_decisions"][0]["decision_type"] == "model_failure"
    assert started.json()["model_decisions"][0]["repair_attempted"] is True
    assert "event: investigation.needs_human" in stream.text
    assert "event: investigation.completed" not in stream.text
    assert secret not in started.text
    assert secret not in stream.text
    assert unauthorized.status_code == 401


def test_retried_recovery_simulation_reuses_the_same_metric_window(experiment_store) -> None:
    alert = experiment_store.list_alerts()[2]
    investigation = experiment_store.create_investigation(
        alert.id,
        "user_analyst",
        "idempotent-recovery-window",
        "heuristic",
    )

    first_before, first_after = experiment_store.simulate_action(
        investigation.id,
        "rollback_release",
    )
    second_before, second_after = experiment_store.simulate_action(
        investigation.id,
        "rollback_release",
    )

    assert second_before.id == first_before.id
    assert second_after.id == first_after.id
    with experiment_store.session_factory() as db:
        count = db.scalar(
            select(func.count())
            .select_from(ExperimentMetricWindowRecord)
            .where(ExperimentMetricWindowRecord.experiment_id == first_after.experiment_id)
        )
    assert count == 2
