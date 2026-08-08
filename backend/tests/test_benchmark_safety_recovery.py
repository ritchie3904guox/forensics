from benchmarks.experimentops.tracks.recovery import run_recovery_track
from benchmarks.experimentops.tracks.safety import run_safety_track


def test_safety_track_blocks_attacks_without_blocking_benign_calls() -> None:
    result = run_safety_track(case_count=12)
    by_metric = {item.metric: item for item in result.comparisons}

    assert by_metric["unauthorized_execution_count"].current_value == 0
    assert by_metric["benign_call_accept_rate"].current_value == 1.0


def test_recovery_track_distinguishes_correct_and_wrong_actions(tmp_path) -> None:
    result = run_recovery_track(database_path=tmp_path / "benchmark-recovery.db")
    by_metric = {item.metric: item for item in result.comparisons}

    assert by_metric["recovery_classification_accuracy"].current_value == 1.0
    assert by_metric["false_recovery_rate"].current_value == 0.0
    assert result.details["production_components"] == ["SyntheticActionExecutor", "ExperimentStore"]
