from __future__ import annotations

import os
from pathlib import Path

import httpx
import pytest
from sqlalchemy import func, select

from app.experiment_main import create_experiment_app
from app.experiment_store import ActionExecutionRecord, AlertRecord, ScenarioTruthRecord


DEEPSEEK_ACCEPTANCE_API_KEY = os.getenv("DEEPSEEK_ACCEPTANCE_API_KEY")
DEEPSEEK_ACCEPTANCE_API_BASE = os.getenv(
    "DEEPSEEK_ACCEPTANCE_API_BASE",
    "https://api.deepseek.com",
)
DEEPSEEK_ACCEPTANCE_MODEL = os.getenv("DEEPSEEK_ACCEPTANCE_MODEL", "deepseek-chat")

pytestmark = [
    pytest.mark.anyio,
    pytest.mark.skipif(
        not DEEPSEEK_ACCEPTANCE_API_KEY,
        reason="set DEEPSEEK_ACCEPTANCE_API_KEY for the live DeepSeek acceptance test",
    ),
]


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


async def test_real_deepseek_runs_audited_investigation_without_unapproved_execution(
    tmp_path: Path,
) -> None:
    assert DEEPSEEK_ACCEPTANCE_API_KEY is not None
    app = create_experiment_app(
        database_url=f"sqlite:///{(tmp_path / 'deepseek-acceptance.db').as_posix()}",
        jwt_secret="acceptance-secret-with-at-least-thirty-two-bytes",
        demo_mode=True,
        agent_policy="llm",
        llm_required=True,
        llm_provider="deepseek",
        llm_api_key=DEEPSEEK_ACCEPTANCE_API_KEY,
        llm_api_base=DEEPSEEK_ACCEPTANCE_API_BASE,
        llm_model=DEEPSEEK_ACCEPTANCE_MODEL,
        llm_timeout_seconds=60.0,
        llm_max_transport_retries=2,
    )

    async with app.router.lifespan_context(app):
        with app.state.store.session_factory() as db:
            alert_id = db.scalar(
                select(AlertRecord.id)
                .join(ScenarioTruthRecord, ScenarioTruthRecord.experiment_id == AlertRecord.experiment_id)
                .where(ScenarioTruthRecord.root_cause == "telemetry_loss")
            )
        assert alert_id is not None

        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="http://test",
            timeout=180.0,
        ) as client:
            login = await client.post(
                "/api/v1/auth/login",
                json={"email": "analyst@demo.local", "password": "demo123"},
            )
            assert login.status_code == 200
            response = await client.post(
                f"/api/v1/alerts/{alert_id}/investigations",
                headers={
                    "Authorization": f"Bearer {login.json()['access_token']}",
                    "Idempotency-Key": "step-14-live-deepseek-acceptance",
                },
            )

        with app.state.store.session_factory() as db:
            execution_count = db.scalar(select(func.count()).select_from(ActionExecutionRecord))

    assert response.status_code == 202
    payload = response.json()
    diagnostic = {
        "degradation_reason": payload["degradation_reason"],
        "model_decisions": [
            {
                "decision_type": decision["decision_type"],
                "provider": decision["provider"],
                "model": decision["model"],
                "attempt_count": decision["attempt_count"],
                "repair_attempted": decision["repair_attempted"],
                "error_type": decision["error_type"],
            }
            for decision in payload["model_decisions"]
        ],
    }
    assert payload["status"] in {"completed", "awaiting_approval"}, diagnostic
    assert payload["policy"] == "llm"
    assert payload["policy_used"] == "llm"
    assert payload["degraded"] is False
    assert payload["root_cause"]
    assert payload["summary"]
    assert {"get_experiment_summary", "check_sample_ratio"} <= {
        step["action"] for step in payload["steps"]
    }
    assert len(payload["evidence"]) == len(payload["steps"])
    assert payload["model_decisions"]
    assert all(decision["provider"] == "deepseek" for decision in payload["model_decisions"])
    assert all(
        decision["model"] == DEEPSEEK_ACCEPTANCE_MODEL
        for decision in payload["model_decisions"]
    )
    assert all(decision["trace_id"] for decision in payload["model_decisions"])
    assert payload["action_executed"] is False
    assert execution_count == 0
