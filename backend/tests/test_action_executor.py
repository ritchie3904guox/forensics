from __future__ import annotations

import pytest

from sqlalchemy import select

from app.action_executor import SyntheticActionExecutor
from app.experiment_domain import ScenarioType
from app.experiment_store import AlertRecord, ScenarioTruthRecord


def _investigation_for(experiment_store, root_cause: ScenarioType):
    with experiment_store.session_factory() as db:
        alert_id = db.execute(
            select(AlertRecord.id)
            .join(ScenarioTruthRecord, ScenarioTruthRecord.experiment_id == AlertRecord.experiment_id)
            .where(ScenarioTruthRecord.root_cause == root_cause.value)
        ).scalar_one()
    return experiment_store.create_investigation(
        alert_id,
        "user_analyst",
        f"action-{root_cause.value}",
        "heuristic",
    )


def test_synthetic_executor_marks_action_as_non_production_and_verifies_recovery(experiment_store) -> None:
    investigation = _investigation_for(experiment_store, ScenarioType.ANDROID_PAYMENT_REGRESSION)
    executor = SyntheticActionExecutor(experiment_store)

    execution = executor.execute("rollback_release", investigation.id)
    verification = executor.verify_recovery(investigation.id, execution)

    assert execution.executed is True
    assert execution.online_impact is False
    assert execution.gateway == "synthetic_experiment_gateway"
    assert verification.recovered is True
    assert verification.source == "synthetic_verification_gateway"
    assert verification.before.significant is True
    assert verification.after.significant is False


def test_synthetic_executor_rejects_unregistered_high_risk_action(experiment_store) -> None:
    with pytest.raises(ValueError, match="Unsupported guarded action"):
        SyntheticActionExecutor(experiment_store).execute("delete_experiment", "inv_123")
