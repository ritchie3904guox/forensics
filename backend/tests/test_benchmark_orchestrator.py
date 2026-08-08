from app.experiment_domain import ScenarioType
from app.simulator import generate_scenario
from benchmarks.experimentops.tracks.orchestrator import run_orchestrator_track, scripted_planner_for_scenario


def test_orchestrator_track_runs_production_baseline_and_adaptive_loop() -> None:
    scenarios = [generate_scenario(kind, seed=5100 + index, split="test") for index, kind in enumerate(ScenarioType)]
    result = run_orchestrator_track(
        scenarios=scenarios,
        current_factory=scripted_planner_for_scenario,
        current_name="scripted_protocol_upper_bound",
        repeats=1,
    )
    by_metric = {item.metric: item for item in result.comparisons}

    assert result.status == "passed"
    assert by_metric["root_cause_accuracy"].current_value == 1.0
    assert by_metric["resolution_accuracy"].current_value == 1.0
    assert by_metric["pass_1"].current_value == 1.0
    assert result.details["production_components"] == ["InvestigationAgent", "AdaptiveInvestigationOrchestrator"]


def test_orchestrator_track_reports_case_clustered_pass_3() -> None:
    scenarios = [generate_scenario(ScenarioType.NORMAL_FLUCTUATION, seed=5200, split="test")]
    result = run_orchestrator_track(
        scenarios=scenarios,
        current_factory=scripted_planner_for_scenario,
        current_name="scripted_protocol_upper_bound",
        repeats=3,
    )

    by_metric = {item.metric: item for item in result.comparisons}
    assert by_metric["pass_3"].sample_size == 1
    assert by_metric["pass_3"].current_value == 1.0
