from app.experiment_domain import ScenarioType
from app.simulator import generate_scenario
from benchmarks.forensics.tracks.task_scheduling import run_task_scheduling_track


def test_task_scheduling_track_hides_truth_and_holds_quality_constant() -> None:
    scenarios = [
        generate_scenario(kind, seed=7100 + index, split="test")
        for index, kind in enumerate(ScenarioType)
    ]

    result = run_task_scheduling_track(
        scenarios=scenarios,
        repeats=3,
        bootstrap_samples=500,
    )
    by_metric = {item.metric: item for item in result.comparisons}

    assert result.status == "passed"
    assert result.details["truth_visible_to_planner"] is False
    assert by_metric["task_success_rate"].baseline_value == 1.0
    assert by_metric["task_success_rate"].current_value == 1.0
    assert (
        by_metric["average_executed_tool_calls"].current_value
        < by_metric["average_executed_tool_calls"].baseline_value
    )
    assert by_metric["duplicate_proposals_per_episode"].baseline_value > 0
    assert by_metric["duplicate_proposals_per_episode"].current_value == 0
    assert by_metric["duplicate_executions_per_episode"].baseline_value == 0
    assert by_metric["duplicate_executions_per_episode"].current_value == 0


def test_task_scheduling_track_clusters_by_scenario_and_varies_paths() -> None:
    scenarios = [
        generate_scenario(ScenarioType.ANDROID_PAYMENT_REGRESSION, seed=7200, split="test"),
        generate_scenario(ScenarioType.CHANNEL_MIX_SHIFT, seed=7201, split="test"),
    ]

    result = run_task_scheduling_track(
        scenarios=scenarios,
        repeats=5,
        seed=91,
        bootstrap_samples=500,
    )
    by_metric = {item.metric: item for item in result.comparisons}

    assert by_metric["average_executed_tool_calls"].sample_size == 2
    assert by_metric["repeated_path_identity_rate"].sample_size == 2
    assert by_metric["repeated_path_identity_rate"].baseline_value == 1.0
    assert by_metric["repeated_path_identity_rate"].current_value < 1.0
    assert result.details["episode_count_per_system"] == 10
    assert result.details["cluster_unit"] == "scenario"
