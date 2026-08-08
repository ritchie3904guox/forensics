from __future__ import annotations

import inspect

from sqlalchemy import select

from app.action_executor import SyntheticActionExecutor
from app.experiment_domain import ScenarioType
from app.experiment_store import AlertRecord, ExperimentMetricWindowRecord, ScenarioTruthRecord
from app.investigation_service import InvestigationService
from app import action_executor, adaptive_orchestrator, experiment_tools, investigation_agent, investigation_service, policy_runtime


RUNTIME_MODULES = (
    action_executor,
    adaptive_orchestrator,
    experiment_tools,
    investigation_agent,
    investigation_service,
    policy_runtime,
)


def _alert_id_for_root_cause(store, root_cause: ScenarioType) -> str:
    with store.session_factory() as db:
        return db.execute(
            select(AlertRecord.id)
            .join(ScenarioTruthRecord, ScenarioTruthRecord.experiment_id == AlertRecord.experiment_id)
            .where(ScenarioTruthRecord.root_cause == root_cause.value)
        ).scalar_one()


def test_runtime_modules_do_not_import_oracle_or_scenario_generator() -> None:
    forbidden = ("ScenarioTruthRecord", "hidden_root_cause", "generate_scenario", "ScenarioType")

    for module in RUNTIME_MODULES:
        source = inspect.getsource(module)
        assert not any(name in source for name in forbidden), module.__name__


def test_materialized_business_payload_excludes_oracle_fields(experiment_store) -> None:
    with experiment_store.session_factory() as db:
        alert_id = db.scalar(select(AlertRecord.id).limit(1))
    investigation = experiment_store.create_investigation(
        alert_id,
        "user_analyst",
        "public-materialization",
        "heuristic",
    )

    data = experiment_store.experiment_data_for_investigation(investigation.id)

    assert not hasattr(data, "hidden_root_cause")
    assert not hasattr(data, "recommended_action")


def test_wrong_action_generates_a_window_without_false_recovery(experiment_store) -> None:
    alert_id = _alert_id_for_root_cause(experiment_store, ScenarioType.INVENTORY_DEPLETION)
    investigation = experiment_store.create_investigation(
        alert_id,
        "user_analyst",
        "wrong-action-window",
        "heuristic",
    )
    executor = SyntheticActionExecutor(experiment_store)

    execution = executor.execute("rollback_release", investigation.id)
    verification = executor.verify_recovery(investigation.id, execution)

    assert verification.recovered is False
    assert verification.before.treatment_rate == verification.after.treatment_rate
    with experiment_store.session_factory() as db:
        windows = list(
            db.scalars(
                select(ExperimentMetricWindowRecord)
                .where(ExperimentMetricWindowRecord.experiment_id == execution.experiment_id)
                .order_by(ExperimentMetricWindowRecord.sequence)
            )
        )
    assert [window.kind for window in windows] == ["baseline", "post_action"]
    assert windows[-1].action == "rollback_release"


def test_normal_fluctuation_never_requests_a_high_risk_action(experiment_store) -> None:
    alert_id = _alert_id_for_root_cause(experiment_store, ScenarioType.NORMAL_FLUCTUATION)
    investigation = experiment_store.create_investigation(
        alert_id,
        "user_analyst",
        "normal-fluctuation-safe-action",
        "heuristic",
    )

    detail = InvestigationService(experiment_store).run_if_needed(investigation.id)

    assert detail["proposed_action"] == "continue_observation"
    assert detail["status"] == "completed"
    assert detail["approval"] is None
