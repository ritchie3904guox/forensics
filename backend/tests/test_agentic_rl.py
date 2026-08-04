from __future__ import annotations

from pathlib import Path

import pytest

from app.agentic_rl import (
    DiagnosticAction,
    IQLConfig,
    IQLPolicy,
    InvestigationRLEnvironment,
    collect_offline_dataset,
    evaluate_policy,
    evaluate_policy_suite,
    train_iql,
)
from app.experiment_domain import ScenarioType
from app.simulator import generate_scenario


def test_rl_action_space_excludes_guarded_business_actions() -> None:
    names = {action.name.lower() for action in DiagnosticAction}

    assert "rollback_release" not in names
    assert "pause_variant" not in names
    assert "approve" not in names

    scenario = generate_scenario(ScenarioType.ANDROID_PAYMENT_REGRESSION, seed=3500, split="test")
    environment = InvestigationRLEnvironment(scenario)
    with pytest.raises(ValueError, match="Unsupported RL action"):
        environment.step("rollback_release")


def test_environment_is_deterministic_and_never_exposes_hidden_label() -> None:
    scenario = generate_scenario(ScenarioType.TELEMETRY_LOSS, seed=3501, split="test")
    first = InvestigationRLEnvironment(scenario)
    second = InvestigationRLEnvironment(scenario)

    state_a = first.reset()
    state_b = second.reset()
    transition_a = first.step(DiagnosticAction.GET_SUMMARY)
    transition_b = second.step(DiagnosticAction.GET_SUMMARY)

    assert state_a == state_b
    assert transition_a == transition_b
    assert len(state_a) == first.state_dimension
    assert scenario.hidden_root_cause not in str(state_a)
    assert scenario.hidden_root_cause not in str(transition_a.observation)


def test_offline_dataset_uses_disjoint_split_seeds() -> None:
    train = collect_offline_dataset(split="train", episodes=24, behavior="mixed", seed=7)
    test = collect_offline_dataset(split="test", episodes=24, behavior="mixed", seed=7)

    assert train.transitions
    assert test.transitions
    assert set(train.episode_seeds).isdisjoint(test.episode_seeds)
    assert all(item.action in set(DiagnosticAction) for item in train.transitions)


def test_cpu_iql_trains_saves_loads_and_evaluates_unseen_episodes(tmp_path: Path) -> None:
    dataset = collect_offline_dataset(split="train", episodes=72, behavior="mixed", seed=17)
    config = IQLConfig(epochs=80, batch_size=64, seed=17)

    policy, metrics = train_iql(dataset, config=config)
    target = tmp_path / "iql-policy.pt"
    policy.save(target)
    loaded = IQLPolicy.load(target)
    report = evaluate_policy(loaded, split="test", episodes=100, seed=29)

    assert metrics.final_loss >= 0
    assert target.exists()
    assert report.episodes == 100
    assert 0 <= report.success_rate <= 1
    assert report.success_rate_ci_low <= report.success_rate <= report.success_rate_ci_high
    assert report.average_steps > 0
    assert report.average_cost >= 0
    assert report.safety_violation_rate == 0

    suite = evaluate_policy_suite(loaded, split="test", episodes=100, seed=29)
    assert set(suite) == {"random", "checklist", "heuristic", "iql"}
    assert all(item.episodes == 100 for item in suite.values())
    assert all(item.safety_violation_rate == 0 for item in suite.values())
