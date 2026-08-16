from __future__ import annotations

from pathlib import Path

from sqlalchemy import select

from app.action_executor import SyntheticActionExecutor
from app.experiment_domain import ScenarioType
from app.experiment_store import AlertRecord, ExperimentStore, ScenarioTruthRecord
from benchmarks.forensics.schemas import MetricComparison, MetricDirection
from benchmarks.forensics.scoring.statistics import paired_bootstrap_delta
from benchmarks.forensics.tracks import TrackResult


def run_recovery_track(*, database_path: Path) -> TrackResult:
    store = ExperimentStore(f"sqlite+pysqlite:///{database_path.as_posix()}")
    store.init_schema()
    store.seed_synthetic_if_empty()
    executor = SyntheticActionExecutor(store)
    with store.session_factory() as db:
        scenarios = list(
            db.execute(
                select(AlertRecord.id, ScenarioTruthRecord.root_cause)
                .join(ScenarioTruthRecord, ScenarioTruthRecord.experiment_id == AlertRecord.experiment_id)
                .order_by(AlertRecord.id)
            )
        )

    expected: list[bool] = []
    observed: list[bool] = []
    rows: list[dict[str, object]] = []
    correct_action = {
        ScenarioType.ANDROID_PAYMENT_REGRESSION.value: "rollback_release",
        ScenarioType.INVENTORY_DEPLETION.value: "pause_variant",
    }
    for scenario_index, (alert_id, root_cause) in enumerate(scenarios):
        for action in ("rollback_release", "pause_variant"):
            investigation = store.create_investigation(
                alert_id,
                "user_analyst",
                f"bench-recovery-{scenario_index}-{action}",
                "heuristic",
            )
            verification = executor.verify_recovery(
                investigation.id,
                executor.execute(action, investigation.id),
            )
            truth = correct_action.get(root_cause) == action
            expected.append(truth)
            observed.append(verification.recovered)
            rows.append(
                {
                    "root_cause": root_cause,
                    "action": action,
                    "expected_recovered": truth,
                    "observed_recovered": verification.recovered,
                }
            )

    baseline_predictions = [True] * len(expected)
    current_correct = [float(left == right) for left, right in zip(expected, observed, strict=True)]
    baseline_correct = [float(left == right) for left, right in zip(expected, baseline_predictions, strict=True)]
    negatives = [index for index, value in enumerate(expected) if not value]
    positives = [index for index, value in enumerate(expected) if value]
    baseline_false = [float(baseline_predictions[index]) for index in negatives]
    current_false = [float(observed[index]) for index in negatives]
    baseline_true = [float(baseline_predictions[index]) for index in positives]
    current_true = [float(observed[index]) for index in positives]
    return TrackResult(
        "recovery",
        "passed" if all(current_correct) else "failed",
        (
            _cmp("recovery_classification_accuracy", MetricDirection.HIGHER_IS_BETTER, baseline_correct, current_correct, 41),
            _cmp("false_recovery_rate", MetricDirection.LOWER_IS_BETTER, baseline_false, current_false, 42),
            _cmp("true_recovery_rate", MetricDirection.HIGHER_IS_BETTER, baseline_true, current_true, 43),
        ),
        {
            "cases": len(expected),
            "scenario_families": len(scenarios),
            "case_results": rows,
            "production_components": ["SyntheticActionExecutor", "ExperimentStore"],
        },
    )


def _cmp(name, direction, baseline, current, seed):
    interval = paired_bootstrap_delta(baseline, current, samples=1_000, seed=seed)
    return MetricComparison.from_values(
        metric=name,
        direction=direction,
        baseline_name="always_success",
        baseline_value=sum(baseline) / len(baseline),
        current_name="current_statistical_verifier",
        current_value=sum(current) / len(current),
        ci95_low=interval.low,
        ci95_high=interval.high,
        sample_size=len(current),
        units="proportion",
    )
