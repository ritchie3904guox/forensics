from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path

import httpx
import pytest
from sqlalchemy import func, select

from app.experiment_main import create_experiment_app
from app.experiment_store import AlertRecord, IncidentMemoryRecord, MemoryConflictRecord, ScenarioTruthRecord
from app.incident_memory import IncidentMemory
from app.persistent_memory import PersistentIncidentMemoryRepository


pytestmark = pytest.mark.anyio


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


def make_app(tmp_path: Path):
    return create_experiment_app(
        database_url=f"sqlite:///{(tmp_path / 'memory.db').as_posix()}",
        jwt_secret="test-secret-with-at-least-thirty-two-bytes",
        demo_mode=True,
        agent_policy="heuristic",
    )


async def login(client: httpx.AsyncClient, email: str) -> str:
    response = await client.post("/api/v1/auth/login", json={"email": email, "password": "demo123"})
    return response.json()["access_token"]


async def start_first_alert(client: httpx.AsyncClient, token: str, key: str) -> dict:
    headers = {"Authorization": f"Bearer {token}"}
    alerts = await client.get("/api/v1/alerts", headers=headers)
    response = await client.post(
        f"/api/v1/alerts/{alerts.json()[0]['id']}/investigations",
        headers={**headers, "Idempotency-Key": key},
    )
    return response.json()


def alert_for_root_cause(app, root_cause: str) -> str:
    with app.state.store.session_factory() as db:
        return db.scalar(
            select(AlertRecord.id)
            .join(ScenarioTruthRecord, ScenarioTruthRecord.experiment_id == AlertRecord.experiment_id)
            .where(ScenarioTruthRecord.root_cause == root_cause)
        )


async def test_investigation_automatically_settles_provisional_facts_and_diagnosis(tmp_path: Path) -> None:
    app = make_app(tmp_path)
    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
            analyst = await login(client, "analyst@demo.local")
            investigation = await start_first_alert(client, analyst, "memory-first")

        with app.state.store.session_factory() as db:
            records = list(
                db.scalars(
                    select(IncidentMemoryRecord).where(
                        IncidentMemoryRecord.investigation_id == investigation["id"]
                    )
                )
            )

    assert any(item.memory_type == "provisional_fact" and item.verification == "provisional" for item in records)
    assert any(item.memory_type == "provisional_incident" and item.verification == "provisional" for item in records)


async def test_later_investigation_retrieves_prior_memory_without_human_confirmation(tmp_path: Path) -> None:
    app = make_app(tmp_path)
    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
            analyst = await login(client, "analyst@demo.local")
            first = await start_first_alert(client, analyst, "memory-source")
            second = await start_first_alert(client, analyst, "memory-consumer")

    assert first["id"] != second["id"]
    assert second["recalled_memory_ids"]


async def test_only_conflicting_verified_facts_create_review_item(tmp_path: Path) -> None:
    app = make_app(tmp_path)
    now = datetime(2026, 8, 4, tzinfo=timezone.utc)
    async with app.router.lifespan_context(app):
        repository = PersistentIncidentMemoryRepository(app.state.store)
        base = dict(
            memory_type="episodic_incident",
            verification="verified",
            confidence=0.95,
            provenance_ids=("ev_1",),
            created_at=now,
            expires_at=None,
        )
        repository.record(
            IncidentMemory(
                id="mem_confirmed_a",
                text="Investigation inv_conflict root cause is telemetry_loss",
                tags={"subject": "inv_conflict", "predicate": "root_cause", "value": "telemetry_loss"},
                **base,
            ),
            investigation_id="inv_conflict",
        )
        repository.record(
            IncidentMemory(
                id="mem_confirmed_b",
                text="Investigation inv_conflict root cause is inventory_depletion",
                tags={"subject": "inv_conflict", "predicate": "root_cause", "value": "inventory_depletion"},
                **base,
            ),
            investigation_id="inv_conflict",
        )
        with app.state.store.session_factory() as db:
            conflict_count = db.scalar(select(func.count()).select_from(MemoryConflictRecord))

    assert conflict_count == 1


async def test_pending_conflict_blocks_stable_promotion_and_trusted_recall(tmp_path: Path) -> None:
    app = make_app(tmp_path)
    now = datetime(2026, 8, 19, tzinfo=timezone.utc)
    async with app.router.lifespan_context(app):
        repository = PersistentIncidentMemoryRepository(app.state.store)

        def verified(memory_id: str, investigation_id: str, value: str) -> IncidentMemory:
            return IncidentMemory(
                id=memory_id,
                text=f"Checkout root cause was {value}.",
                memory_type="episodic_incident",
                verification="verified",
                confidence=0.94,
                provenance_ids=(f"{investigation_id}_evidence",),
                tags={
                    "product": "forensics",
                    "memory_scope": "checkout_conversion:v1",
                    "subject": f"experiment:{investigation_id}",
                    "predicate": "root_cause",
                    "value": value,
                    "semantic_key": f"checkout_conversion:v1:{value}",
                },
                created_at=now,
            )

        target = repository.record(
            verified("mem_target_1", "inv_1", "release_regression"),
            investigation_id="inv_1",
        )
        conflict = repository.record(
            verified("mem_conflict", "inv_1", "inventory_depletion"),
            investigation_id="inv_1",
        )
        repository.record(
            verified("mem_target_2", "inv_2", "release_regression"),
            investigation_id="inv_2",
        )
        target = repository.record(
            verified("mem_target_3", "inv_3", "release_regression"),
            investigation_id="inv_3",
        )
        repository.rebuild_index()

        assert target.verification == "verified"
        assert target.verified_support_investigation_ids == ["inv_1", "inv_2", "inv_3"]
        recalled_ids = {
            item.memory.id
            for item in repository.search_trusted(
                "checkout root cause",
                tags={"product": "forensics"},
                limit=5,
            )
        }

    assert target.id not in recalled_ids
    assert conflict.id not in recalled_ids


async def test_recovery_verification_promotes_existing_diagnosis_without_duplicate(tmp_path: Path) -> None:
    app = make_app(tmp_path)
    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
            analyst = await login(client, "analyst@demo.local")
            alert_id = alert_for_root_cause(app, "android_payment_regression")
            started = await client.post(
                f"/api/v1/alerts/{alert_id}/investigations",
                headers={"Authorization": f"Bearer {analyst}", "Idempotency-Key": "memory-promotion"},
            )
            investigation = started.json()
            approver = await login(client, "approver@demo.local")
            await client.post(
                f"/api/v1/approvals/{investigation['approval']['id']}/decision",
                json={"decision": "approved", "expected_version": investigation["version"]},
                headers={"Authorization": f"Bearer {approver}", "Idempotency-Key": "memory-promote-once"},
            )

        with app.state.store.session_factory() as db:
            diagnoses = list(
                db.scalars(
                    select(IncidentMemoryRecord).where(
                        IncidentMemoryRecord.investigation_id == investigation["id"],
                        IncidentMemoryRecord.memory_type.in_(("candidate_hypothesis", "episodic_incident")),
                    )
                )
            )

    assert len(diagnoses) == 1
    assert diagnoses[0].memory_type == "episodic_incident"
    assert diagnoses[0].verification == "verified"
    assert diagnoses[0].expires_at is None
    assert "Observed incident context:" in diagnoses[0].text
    assert "metric:" in diagnoses[0].text
