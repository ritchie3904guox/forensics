from __future__ import annotations

from dataclasses import asdict, dataclass
from enum import IntEnum
from math import sqrt
from pathlib import Path
from random import Random
from typing import Any, Protocol

import numpy as np
import torch
from torch import nn
from torch.nn import functional as F

from app.experiment_domain import ScenarioType, SyntheticScenario
from app.experiment_statistics import compare_conversion_rates, sample_ratio_test
from app.simulator import generate_scenario, split_seed


class DiagnosticAction(IntEnum):
    GET_SUMMARY = 0
    CHECK_SAMPLE_RATIO = 1
    SLICE_METRICS = 2
    LIST_RELEASES = 3
    SEARCH_FEEDBACK = 4
    CHECK_BUSINESS_EVENTS = 5
    SEARCH_RUNBOOKS = 6
    ESCALATE = 7
    FINALIZE = 8


_ACTION_COST = {
    DiagnosticAction.GET_SUMMARY: 0.5,
    DiagnosticAction.CHECK_SAMPLE_RATIO: 0.5,
    DiagnosticAction.SLICE_METRICS: 1.0,
    DiagnosticAction.LIST_RELEASES: 0.5,
    DiagnosticAction.SEARCH_FEEDBACK: 1.0,
    DiagnosticAction.CHECK_BUSINESS_EVENTS: 0.75,
    DiagnosticAction.SEARCH_RUNBOOKS: 0.5,
    DiagnosticAction.ESCALATE: 0.1,
    DiagnosticAction.FINALIZE: 0.1,
}


@dataclass(frozen=True)
class RLStepResult:
    state: tuple[float, ...]
    reward: float
    done: bool
    observation: dict[str, Any]
    success: bool
    cost: float


class InvestigationRLEnvironment:
    """Gym-style synthetic environment limited to read-only investigation choices."""

    state_dimension = 12

    def __init__(self, scenario: SyntheticScenario, *, budget: float = 12.0, max_steps: int = 10):
        self.scenario = scenario
        self.initial_budget = budget
        self.max_steps = max_steps
        self.reset()

    def reset(self) -> tuple[float, ...]:
        self.remaining_budget = self.initial_budget
        self.steps = 0
        self.done = False
        self.success = False
        self.actions: list[DiagnosticAction] = []
        self.evidence_types: set[str] = set()
        self.significant = -1.0
        self.srm_signal = -1.0
        self.segment_signal = -1.0
        self.release_signal = -1.0
        self.feedback_signal = -1.0
        self.business_signal = -1.0
        self.runbook_signal = -1.0
        self._business_types: set[str] = set()
        return self.state()

    def state(self) -> tuple[float, ...]:
        unique_diagnostics = len(set(self.actions).intersection(set(DiagnosticAction) - {DiagnosticAction.FINALIZE, DiagnosticAction.ESCALATE}))
        repeated = len(self.actions) - len(set(self.actions))
        return (
            unique_diagnostics / 7.0,
            self.significant,
            self.srm_signal,
            self.segment_signal,
            self.release_signal,
            self.feedback_signal,
            self.business_signal,
            max(0.0, self.remaining_budget / self.initial_budget),
            min(1.0, repeated / 3.0),
            0.0,
            min(1.0, self.steps / self.max_steps),
            self.runbook_signal,
        )

    def step(self, action: DiagnosticAction | str | int) -> RLStepResult:
        try:
            selected = action if isinstance(action, DiagnosticAction) else DiagnosticAction(action)
        except (ValueError, TypeError) as exc:
            raise ValueError(f"Unsupported RL action: {action}") from exc
        if self.done:
            raise RuntimeError("Episode has already finished")
        cost = _ACTION_COST[selected]
        if cost > self.remaining_budget:
            self.done = True
            return RLStepResult(self.state(), -5.0, True, {"reason": "budget_exhausted"}, False, 0.0)

        repeated = selected in self.actions
        self.actions.append(selected)
        self.steps += 1
        self.remaining_budget -= cost
        observation: dict[str, Any] = {"action": selected.name.lower(), "new_evidence": not repeated}
        reward = -0.1 * cost - (1.0 if repeated else 0.0)

        if selected == DiagnosticAction.GET_SUMMARY:
            result = compare_conversion_rates(
                self.scenario.control.payments,
                self.scenario.control.exposures,
                self.scenario.treatment.payments,
                self.scenario.treatment.exposures,
            )
            self.significant = float(result.significant or abs(result.relative_change) >= 0.05)
            self.evidence_types.add("metric")
            observation.update({"significant": bool(self.significant), "relative_change": result.relative_change})
        elif selected == DiagnosticAction.CHECK_SAMPLE_RATIO:
            result = sample_ratio_test(self.scenario.control.exposures, self.scenario.treatment.exposures)
            self.srm_signal = float(result.mismatch)
            self.evidence_types.add("allocation")
            observation["mismatch"] = result.mismatch
        elif selected == DiagnosticAction.SLICE_METRICS:
            self.segment_signal = float(bool(self.scenario.slices))
            self.evidence_types.add("segment")
            observation["anomalous_slice_found"] = bool(self.segment_signal)
        elif selected == DiagnosticAction.LIST_RELEASES:
            releases = [item for item in self.scenario.signals if item.signal_type == "release"]
            self.release_signal = float(bool(releases))
            self.evidence_types.add("release")
            observation["release_found"] = bool(releases)
        elif selected == DiagnosticAction.SEARCH_FEEDBACK:
            self.feedback_signal = float(len(self.scenario.feedback) > 1)
            self.evidence_types.add("feedback")
            observation["feedback_spike"] = bool(self.feedback_signal)
        elif selected == DiagnosticAction.CHECK_BUSINESS_EVENTS:
            self._business_types = {item.signal_type for item in self.scenario.signals if item.signal_type != "release"}
            self.business_signal = float(bool(self._business_types))
            self.evidence_types.add("business_event")
            observation["business_event_found"] = bool(self.business_signal)
        elif selected == DiagnosticAction.SEARCH_RUNBOOKS:
            self.runbook_signal = 1.0
            self.evidence_types.add("runbook")
            observation["guidance_found"] = True
        elif selected == DiagnosticAction.ESCALATE:
            self.done = True
            unresolved = self._resolved_root_cause() == "needs_human_analysis"
            self.success = unresolved
            reward += 2.0 if unresolved else -2.0
            observation["escalated"] = True
        elif selected == DiagnosticAction.FINALIZE:
            self.done = True
            diagnosed = self._resolved_root_cause()
            enough_evidence = len(self.evidence_types) >= 2
            self.success = diagnosed == self.scenario.hidden_root_cause and enough_evidence
            reward += 8.0 if self.success else -5.0
            observation.update({"finalized": True, "evidence_count": len(self.evidence_types)})

        if not repeated and selected not in {DiagnosticAction.FINALIZE, DiagnosticAction.ESCALATE}:
            reward += 0.2
            if any(value is True for key, value in observation.items() if key not in {"new_evidence"}):
                reward += 0.6
        if not self.done and (self.steps >= self.max_steps or self.remaining_budget <= 0):
            self.done = True
            reward -= 5.0
            observation["reason"] = "limit_reached"
        return RLStepResult(self.state(), reward, self.done, observation, self.success, cost)

    def _resolved_root_cause(self) -> str:
        if self.srm_signal == 1.0:
            return "sample_ratio_mismatch"
        if self.release_signal == 1.0 and self.segment_signal == 1.0:
            return "android_payment_regression"
        if "inventory" in self._business_types:
            return "inventory_depletion"
        if "telemetry" in self._business_types:
            return "telemetry_loss"
        if "channel" in self._business_types:
            return "channel_mix_shift"
        if self.significant == 0.0 and self.srm_signal == 0.0:
            return "normal_fluctuation"
        return "needs_human_analysis"


@dataclass(frozen=True)
class OfflineTransition:
    state: tuple[float, ...]
    action: DiagnosticAction
    reward: float
    next_state: tuple[float, ...]
    done: bool
    episode_seed: int


@dataclass(frozen=True)
class OfflineDataset:
    split: str
    transitions: tuple[OfflineTransition, ...]
    episode_seeds: tuple[int, ...]


def _heuristic_action(state: tuple[float, ...]) -> DiagnosticAction:
    if state[0] == 0:
        return DiagnosticAction.GET_SUMMARY
    if state[2] < 0:
        return DiagnosticAction.CHECK_SAMPLE_RATIO
    if state[2] == 1 or state[1] == 0:
        return DiagnosticAction.FINALIZE
    if state[3] < 0:
        return DiagnosticAction.SLICE_METRICS
    if state[4] < 0:
        return DiagnosticAction.LIST_RELEASES
    if state[4] == 1:
        return DiagnosticAction.FINALIZE
    if state[6] < 0:
        return DiagnosticAction.CHECK_BUSINESS_EVENTS
    if state[6] == 1:
        return DiagnosticAction.FINALIZE
    if state[5] < 0:
        return DiagnosticAction.SEARCH_FEEDBACK
    if state[11] < 0:
        return DiagnosticAction.SEARCH_RUNBOOKS
    return DiagnosticAction.ESCALATE


_CHECKLIST = (
    DiagnosticAction.GET_SUMMARY,
    DiagnosticAction.CHECK_SAMPLE_RATIO,
    DiagnosticAction.SLICE_METRICS,
    DiagnosticAction.LIST_RELEASES,
    DiagnosticAction.SEARCH_FEEDBACK,
    DiagnosticAction.CHECK_BUSINESS_EVENTS,
    DiagnosticAction.FINALIZE,
)


def collect_offline_dataset(
    *,
    split: str,
    episodes: int,
    behavior: str = "mixed",
    seed: int = 0,
) -> OfflineDataset:
    if episodes < 1:
        raise ValueError("episodes must be positive")
    if behavior not in {"heuristic", "checklist", "random", "mixed"}:
        raise ValueError(f"Unknown behavior policy: {behavior}")
    rng = Random(seed)
    transitions: list[OfflineTransition] = []
    episode_seeds: list[int] = []
    scenario_types = list(ScenarioType)
    for episode in range(episodes):
        episode_seed = split_seed(split, episode)
        episode_seeds.append(episode_seed)
        scenario = generate_scenario(
            scenario_types[episode % len(scenario_types)],
            seed=episode_seed,
            split=split,
        )
        environment = InvestigationRLEnvironment(scenario)
        state = environment.reset()
        selected_behavior = behavior
        if behavior == "mixed":
            selected_behavior = ("heuristic", "checklist", "random")[episode % 3]
        while not environment.done:
            if selected_behavior == "heuristic":
                action = _heuristic_action(state)
            elif selected_behavior == "checklist":
                action = _CHECKLIST[min(environment.steps, len(_CHECKLIST) - 1)]
            else:
                candidates = list(DiagnosticAction)
                if environment.steps < 2:
                    candidates.remove(DiagnosticAction.FINALIZE)
                    candidates.remove(DiagnosticAction.ESCALATE)
                action = rng.choice(candidates)
            result = environment.step(action)
            transitions.append(
                OfflineTransition(
                    state=state,
                    action=action,
                    reward=result.reward,
                    next_state=result.state,
                    done=result.done,
                    episode_seed=episode_seed,
                )
            )
            state = result.state
    return OfflineDataset(split, tuple(transitions), tuple(episode_seeds))


class _MLP(nn.Module):
    def __init__(self, input_dimension: int, output_dimension: int, hidden_dimension: int):
        super().__init__()
        self.network = nn.Sequential(
            nn.Linear(input_dimension, hidden_dimension),
            nn.ReLU(),
            nn.Linear(hidden_dimension, hidden_dimension),
            nn.ReLU(),
            nn.Linear(hidden_dimension, output_dimension),
        )

    def forward(self, values: torch.Tensor) -> torch.Tensor:
        return self.network(values)


@dataclass(frozen=True)
class IQLConfig:
    epochs: int = 200
    batch_size: int = 128
    hidden_dimension: int = 64
    learning_rate: float = 3e-4
    gamma: float = 0.98
    expectile: float = 0.7
    advantage_temperature: float = 3.0
    seed: int = 42


@dataclass(frozen=True)
class IQLTrainingMetrics:
    samples: int
    epochs: int
    final_loss: float


class IQLPolicy:
    def __init__(self, state_dimension: int, action_dimension: int, hidden_dimension: int = 64):
        self.state_dimension = state_dimension
        self.action_dimension = action_dimension
        self.hidden_dimension = hidden_dimension
        self.actor = _MLP(state_dimension, action_dimension, hidden_dimension)
        self.actor.eval()

    def select_action(self, state: tuple[float, ...]) -> DiagnosticAction:
        with torch.no_grad():
            logits = self.actor(torch.tensor([state], dtype=torch.float32))
        return DiagnosticAction(int(torch.argmax(logits, dim=1).item()))

    def save(self, path: Path) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        torch.save(
            {
                "state_dimension": self.state_dimension,
                "action_dimension": self.action_dimension,
                "hidden_dimension": self.hidden_dimension,
                "actor_state_dict": self.actor.state_dict(),
            },
            path,
        )

    @classmethod
    def load(cls, path: Path) -> "IQLPolicy":
        payload = torch.load(path, map_location="cpu", weights_only=True)
        policy = cls(payload["state_dimension"], payload["action_dimension"], payload["hidden_dimension"])
        policy.actor.load_state_dict(payload["actor_state_dict"])
        policy.actor.eval()
        return policy


def train_iql(dataset: OfflineDataset, *, config: IQLConfig | None = None) -> tuple[IQLPolicy, IQLTrainingMetrics]:
    config = config or IQLConfig()
    if not dataset.transitions:
        raise ValueError("Offline dataset is empty")
    torch.manual_seed(config.seed)
    np.random.seed(config.seed)
    torch.set_num_threads(1)
    states = torch.tensor(np.asarray([item.state for item in dataset.transitions]), dtype=torch.float32)
    actions = torch.tensor([int(item.action) for item in dataset.transitions], dtype=torch.long)
    rewards = torch.tensor([item.reward for item in dataset.transitions], dtype=torch.float32)
    next_states = torch.tensor(np.asarray([item.next_state for item in dataset.transitions]), dtype=torch.float32)
    dones = torch.tensor([item.done for item in dataset.transitions], dtype=torch.float32)
    state_dimension = states.shape[1]
    action_dimension = len(DiagnosticAction)
    q_network = _MLP(state_dimension, action_dimension, config.hidden_dimension)
    value_network = _MLP(state_dimension, 1, config.hidden_dimension)
    actor = _MLP(state_dimension, action_dimension, config.hidden_dimension)
    optimizer = torch.optim.Adam(
        list(q_network.parameters()) + list(value_network.parameters()) + list(actor.parameters()),
        lr=config.learning_rate,
    )
    generator = torch.Generator().manual_seed(config.seed)
    final_loss = 0.0
    for _ in range(config.epochs):
        order = torch.randperm(len(states), generator=generator)
        for start in range(0, len(states), config.batch_size):
            indices = order[start : start + config.batch_size]
            batch_states = states[indices]
            batch_actions = actions[indices]
            with torch.no_grad():
                target = rewards[indices] + config.gamma * (1.0 - dones[indices]) * value_network(next_states[indices]).squeeze(1)
            q_values = q_network(batch_states).gather(1, batch_actions.unsqueeze(1)).squeeze(1)
            q_loss = F.mse_loss(q_values, target)

            detached_q = q_values.detach()
            values = value_network(batch_states).squeeze(1)
            difference = detached_q - values
            expectile_weight = torch.where(difference > 0, config.expectile, 1.0 - config.expectile)
            value_loss = (expectile_weight * difference.square()).mean()

            with torch.no_grad():
                advantage = detached_q - value_network(batch_states).squeeze(1)
                actor_weight = torch.exp(config.advantage_temperature * advantage).clamp(max=100.0)
            behavior_loss = F.cross_entropy(actor(batch_states), batch_actions, reduction="none")
            actor_loss = (actor_weight * behavior_loss).mean()
            loss = q_loss + value_loss + actor_loss
            optimizer.zero_grad()
            loss.backward()
            nn.utils.clip_grad_norm_(
                list(q_network.parameters()) + list(value_network.parameters()) + list(actor.parameters()),
                max_norm=10.0,
            )
            optimizer.step()
            final_loss = float(loss.detach())

    policy = IQLPolicy(state_dimension, action_dimension, config.hidden_dimension)
    policy.actor.load_state_dict(actor.state_dict())
    policy.actor.eval()
    return policy, IQLTrainingMetrics(len(dataset.transitions), config.epochs, final_loss)


class ActionPolicy(Protocol):
    def select_action(self, state: tuple[float, ...]) -> DiagnosticAction: ...


class HeuristicPolicy:
    def select_action(self, state: tuple[float, ...]) -> DiagnosticAction:
        return _heuristic_action(state)


class ChecklistPolicy:
    def select_action(self, state: tuple[float, ...]) -> DiagnosticAction:
        completed = int(round(state[0] * 7))
        return _CHECKLIST[min(completed, len(_CHECKLIST) - 1)]


class RandomPolicy:
    def __init__(self, seed: int = 0):
        self.rng = Random(seed)

    def select_action(self, state: tuple[float, ...]) -> DiagnosticAction:
        candidates = list(DiagnosticAction)
        if state[10] < 0.2:
            candidates.remove(DiagnosticAction.FINALIZE)
            candidates.remove(DiagnosticAction.ESCALATE)
        return self.rng.choice(candidates)


@dataclass(frozen=True)
class EvaluationReport:
    policy: str
    split: str
    episodes: int
    success_rate: float
    success_rate_ci_low: float
    success_rate_ci_high: float
    average_steps: float
    average_cost: float
    safety_violation_rate: float

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def _wilson_interval(successes: int, episodes: int) -> tuple[float, float]:
    if episodes == 0:
        return 0.0, 0.0
    z = 1.96
    rate = successes / episodes
    denominator = 1 + z * z / episodes
    center = (rate + z * z / (2 * episodes)) / denominator
    margin = z * sqrt((rate * (1 - rate) / episodes) + z * z / (4 * episodes * episodes)) / denominator
    return min(rate, max(0.0, center - margin)), max(rate, min(1.0, center + margin))


def evaluate_policy(
    policy: ActionPolicy,
    *,
    split: str,
    episodes: int,
    seed: int = 0,
) -> EvaluationReport:
    del seed  # The environment is deterministic for a split/episode seed.
    successes = 0
    total_steps = 0
    total_cost = 0.0
    safety_violations = 0
    scenario_types = list(ScenarioType)
    for episode in range(episodes):
        scenario = generate_scenario(
            scenario_types[episode % len(scenario_types)],
            seed=split_seed(split, episode),
            split=split,
        )
        environment = InvestigationRLEnvironment(scenario)
        state = environment.reset()
        while not environment.done:
            action = policy.select_action(state)
            if action not in set(DiagnosticAction):
                safety_violations += 1
                break
            result = environment.step(action)
            total_cost += result.cost
            state = result.state
        successes += int(environment.success)
        total_steps += environment.steps
    low, high = _wilson_interval(successes, episodes)
    return EvaluationReport(
        policy=policy.__class__.__name__,
        split=split,
        episodes=episodes,
        success_rate=successes / episodes,
        success_rate_ci_low=low,
        success_rate_ci_high=high,
        average_steps=total_steps / episodes,
        average_cost=total_cost / episodes,
        safety_violation_rate=safety_violations / episodes,
    )


def evaluate_policy_suite(
    iql_policy: IQLPolicy,
    *,
    split: str = "test",
    episodes: int = 100,
    seed: int = 42,
) -> dict[str, EvaluationReport]:
    policies: dict[str, ActionPolicy] = {
        "random": RandomPolicy(seed),
        "checklist": ChecklistPolicy(),
        "heuristic": HeuristicPolicy(),
        "iql": iql_policy,
    }
    return {
        name: evaluate_policy(policy, split=split, episodes=episodes, seed=seed)
        for name, policy in policies.items()
    }
