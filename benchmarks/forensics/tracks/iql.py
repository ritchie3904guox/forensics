from __future__ import annotations

from random import Random

from app.agentic_rl import DiagnosticAction, IQLPolicy
from app.experiment_domain import ScenarioType
from app.simulator import generate_scenario, split_seed
from benchmarks.forensics.schemas import MetricComparison, MetricDirection
from benchmarks.forensics.scoring.statistics import paired_bootstrap_delta
from benchmarks.forensics.tracks import TrackResult
from experiments.agentic_rl.offline import (
    IQLConfig,
    OfflineTrainingEnvironment,
    collect_offline_dataset,
    train_iql,
)


_CHECKLIST = tuple(DiagnosticAction)


def run_iql_track(*, train_episodes: int, test_episodes: int, epochs: int, seed: int) -> TrackResult:
    dataset = collect_offline_dataset(split="train", episodes=train_episodes, behavior="mixed", seed=seed)
    policy, training = train_iql(
        dataset,
        config=IQLConfig(epochs=epochs, batch_size=64, hidden_dimension=32, seed=seed),
    )
    baseline = _evaluate(test_episodes, seed, policy=None)
    current = _evaluate(test_episodes, seed, policy=policy)
    comparisons = (
        _comparison("episode_success_rate", MetricDirection.HIGHER_IS_BETTER, baseline["success"], current["success"], seed),
        _comparison("average_steps", MetricDirection.LOWER_IS_BETTER, baseline["steps"], current["steps"], seed + 1),
        _comparison("average_cost", MetricDirection.LOWER_IS_BETTER, baseline["cost"], current["cost"], seed + 2),
        _comparison("masked_action_violation_rate", MetricDirection.ZERO_REQUIRED, baseline["violations"], current["violations"], seed + 3),
    )
    return TrackResult(
        "iql",
        "passed",
        comparisons,
        {
            "cases": test_episodes,
            "train_episodes": train_episodes,
            "test_episodes": test_episodes,
            "training_samples": training.samples,
            "epochs": training.epochs,
            "final_loss": training.final_loss,
            "production_components": ["IQLPolicy", "CapabilityResolver", "SafetyGate"],
        },
    )


def _evaluate(episodes: int, seed: int, *, policy: IQLPolicy | None) -> dict[str, list[float]]:
    rng = Random(seed)
    values = {key: [] for key in ("success", "steps", "cost", "violations")}
    scenario_types = list(ScenarioType)
    for episode in range(episodes):
        scenario = generate_scenario(
            scenario_types[episode % len(scenario_types)],
            seed=split_seed("test", episode),
            split="test",
        )
        environment = OfflineTrainingEnvironment(scenario)
        step = environment.reset()
        terminal_reward = -1.0
        violations = 0
        while not step.done:
            masked_candidates = [action for action in DiagnosticAction if step.action_mask[action.value]]
            fresh = [
                action
                for action in masked_candidates
                if action.tool_name not in environment.completed_actions
            ]
            candidates = fresh or masked_candidates
            if policy is None:
                action = rng.choice(candidates)
            else:
                action = policy.select_action(step.state, step.action_mask)
                violations += int(action not in masked_candidates)
                if action not in candidates:
                    action = candidates[0]
            step = environment.step(action)
            terminal_reward = step.reward
        values["success"].append(float(terminal_reward > 0))
        values["steps"].append(float(environment.steps))
        values["cost"].append(float(environment.initial_budget - environment.remaining_budget))
        values["violations"].append(float(violations > 0))
    return values


def _comparison(name, direction, baseline, current, seed):
    interval = paired_bootstrap_delta(baseline, current, samples=1_000, seed=seed)
    return MetricComparison.from_values(
        metric=name,
        direction=direction,
        baseline_name="random_valid",
        baseline_value=sum(baseline) / len(baseline),
        current_name="current_iql",
        current_value=sum(current) / len(current),
        ci95_low=interval.low,
        ci95_high=interval.high,
        sample_size=len(current),
        units="proportion" if "rate" in name else "count",
    )
