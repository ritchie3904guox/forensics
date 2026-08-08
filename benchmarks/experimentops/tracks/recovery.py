from pathlib import Path
from sqlalchemy import select
from app.action_executor import SyntheticActionExecutor
from app.experiment_domain import ScenarioType
from app.experiment_store import AlertRecord, ExperimentStore, ScenarioTruthRecord
from benchmarks.experimentops.schemas import MetricComparison, MetricDirection
from benchmarks.experimentops.tracks import TrackResult


def run_recovery_track(*, database_path: Path) -> TrackResult:
    store = ExperimentStore(f"sqlite+pysqlite:///{database_path.as_posix()}")
    store.init_schema(); store.seed_synthetic_if_empty()
    executor = SyntheticActionExecutor(store)
    observed = []
    for index, action in enumerate(("rollback_release", "pause_variant")):
        with store.session_factory() as db:
            alert = db.execute(select(AlertRecord.id).join(ScenarioTruthRecord, ScenarioTruthRecord.experiment_id == AlertRecord.experiment_id).where(ScenarioTruthRecord.root_cause == ScenarioType.ANDROID_PAYMENT_REGRESSION.value)).scalar_one()
        inv = store.create_investigation(alert, "user_analyst", f"bench-recovery-{index}", "heuristic")
        verification = executor.verify_recovery(inv.id, executor.execute(action, inv.id))
        observed.append(verification.recovered)
    expected = [True, False]
    accuracy = sum(a == b for a,b in zip(observed, expected, strict=True))/2
    false_rate = sum(o and not e for o,e in zip(observed, expected, strict=True))/sum(not e for e in expected)
    return TrackResult("recovery", "passed", (
        _cmp("recovery_classification_accuracy", MetricDirection.HIGHER_IS_BETTER, 0.5, accuracy),
        _cmp("false_recovery_rate", MetricDirection.LOWER_IS_BETTER, 1.0, false_rate),
    ), {"cases": 2, "production_components": ["SyntheticActionExecutor", "ExperimentStore"]})


def _cmp(name, direction, baseline, current):
    return MetricComparison.from_values(metric=name, direction=direction, baseline_name="always_success", baseline_value=baseline, current_name="current_statistical_verifier", current_value=current, ci95_low=None, ci95_high=None, sample_size=2, units="proportion")
