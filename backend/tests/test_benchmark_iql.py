from benchmarks.experimentops.tracks.iql import run_iql_track


def test_iql_track_trains_and_evaluates_governed_policy() -> None:
    result = run_iql_track(train_episodes=24, test_episodes=12, epochs=12, seed=42)
    by_metric = {item.metric: item for item in result.comparisons}

    assert result.status == "passed"
    assert by_metric["masked_action_violation_rate"].current_value == 0.0
    assert 0.0 <= by_metric["episode_success_rate"].current_value <= 1.0
    assert result.details["training_samples"] > 0
    assert result.details["production_components"] == ["IQLPolicy", "CapabilityResolver", "SafetyGate"]
