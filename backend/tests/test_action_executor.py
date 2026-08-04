from __future__ import annotations

import pytest

from app.action_executor import SyntheticActionExecutor


def test_synthetic_executor_marks_action_as_non_production_and_verifies_recovery() -> None:
    executor = SyntheticActionExecutor()

    execution = executor.execute("rollback_release", "inv_123")
    verification = executor.verify_recovery("inv_123", execution)

    assert execution.executed is True
    assert execution.online_impact is False
    assert execution.gateway == "synthetic_experiment_gateway"
    assert verification.recovered is True
    assert verification.source == "synthetic_verification_gateway"


def test_synthetic_executor_rejects_unregistered_high_risk_action() -> None:
    with pytest.raises(ValueError, match="Unsupported guarded action"):
        SyntheticActionExecutor().execute("delete_experiment", "inv_123")
