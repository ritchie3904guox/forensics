from __future__ import annotations

from dataclasses import dataclass
from random import Random
from typing import Any

import numpy as np
import torch
from torch import nn
from torch.nn import functional as F

from app.agentic_rl import (
    ACTION_NAMES,
    ACTION_SCHEMA_VERSION,
    STATE_FEATURE_NAMES,
    STATE_SCHEMA_VERSION,
    ControlledToolArgumentParser,
    DiagnosticAction,
    IQLPolicy,
    PolicyArgumentContext,
    build_policy_state,
)
from app.experiment_domain import ScenarioType, SyntheticScenario
from app.experiment_tools import ScenarioGateway, execute_tool
from app.investigation_ledger import InvestigationLifecycle, InvestigationReasoningPhase
from app.simulator import generate_scenario, split_seed
from app.tool_registry import (
    ALL_TOOL_PERMISSIONS,
    AgentState,
    CapabilityResolver,
    InvestigationAuditPhase,
    SafetyGate,
    ToolCallRecord,
    default_tool_registry,
)


@dataclass(frozen=True)
class OfflineStep:
    state: tuple[float, ...]
    action_mask: tuple[bool, ...]
    observation: dict[str, Any]
    reward: float
    done: bool


@dataclass(frozen=True)
class OfflineTransition:
    trajectory_id: str
    step_index: int
    state: tuple[float, ...]
    action_mask: tuple[bool, ...]
    action: DiagnosticAction
    reward: float
    next_state: tuple[float, ...]
    next_action_mask: tuple[bool, ...]
    done: bool
    episode_seed: int


@dataclass(frozen=True)
class OfflineDataset:
    split: str
    transitions: tuple[OfflineTransition, ...]
    episode_seeds: tuple[int, ...]
    metadata: dict[str, Any]


class OfflineTrainingEnvironment:
    """Synthetic data generator. Oracle labels and reward shaping stay in this module."""

    def __init__(self, scenario: SyntheticScenario, *, budget: float = 12.0, max_steps: int = 8):
        self.scenario = scenario
        self.initial_budget = budget
        self.max_steps = max_steps
        self.registry = default_tool_registry()
        self.resolver = CapabilityResolver(self.registry)
        self.safety_gate = SafetyGate(self.registry)
        self.parser = ControlledToolArgumentParser()
        self.gateway = ScenarioGateway(scenario)
        self.reset()

    def reset(self) -> OfflineStep:
        self.remaining_budget = self.initial_budget
        self.steps = 0
        self.done = False
        self.completed_actions: set[str] = set()
        self.history: list[ToolCallRecord] = []
        self.observations: dict[str, dict[str, Any]] = {}
        encoded = build_policy_state(self.agent_state(), self.resolver)
        return OfflineStep(encoded.vector, encoded.action_mask, {}, 0.0, False)

    def agent_state(self) -> AgentState:
        if self.done:
            lifecycle = InvestigationLifecycle.COMPLETED
            reasoning_phase = InvestigationReasoningPhase.RESOLUTION
            audit_phase = InvestigationAuditPhase.RESOLUTION
            needed: set[str] = set()
        elif "get_experiment_summary" not in self.completed_actions:
            lifecycle = InvestigationLifecycle.RUNNING
            reasoning_phase = InvestigationReasoningPhase.PREFLIGHT
            audit_phase = InvestigationAuditPhase.TRIAGE
            needed = {"metric"}
        elif "query_funnel_metrics" not in self.completed_actions:
            lifecycle = InvestigationLifecycle.RUNNING
            reasoning_phase = InvestigationReasoningPhase.PREFLIGHT
            audit_phase = InvestigationAuditPhase.TRIAGE
            needed = {"metric"}
        elif "check_sample_ratio" not in self.completed_actions:
            lifecycle = InvestigationLifecycle.RUNNING
            reasoning_phase = InvestigationReasoningPhase.PREFLIGHT
            audit_phase = InvestigationAuditPhase.DATA_QUALITY
            needed = {"allocation"}
        elif "slice_metrics" not in self.completed_actions:
            lifecycle = InvestigationLifecycle.RUNNING
            reasoning_phase = InvestigationReasoningPhase.ADAPTIVE_INVESTIGATION
            audit_phase = InvestigationAuditPhase.SEGMENTATION
            needed = {"segment"}
        else:
            lifecycle = InvestigationLifecycle.RUNNING
            reasoning_phase = InvestigationReasoningPhase.ADAPTIVE_INVESTIGATION
            audit_phase = InvestigationAuditPhase.CORRELATION
            needed = set()
        return AgentState(
            lifecycle=lifecycle,
            reasoning_phase=reasoning_phase,
            audit_phase=audit_phase,
            completed_actions=frozenset(self.completed_actions),
            needed_evidence_types=frozenset(needed),
            remaining_budget=self.remaining_budget,
            permissions=ALL_TOOL_PERMISSIONS,
            tool_history=tuple(self.history),
        )

    def policy_state(self) -> OfflineStep:
        encoded = build_policy_state(self.agent_state(), self.resolver)
        return OfflineStep(encoded.vector, encoded.action_mask, {}, 0.0, self.done)

    def step(self, action: DiagnosticAction | int) -> OfflineStep:
        if self.done:
            raise RuntimeError("Offline episode has already finished")
        selected = action if isinstance(action, DiagnosticAction) else DiagnosticAction(action)
        before = build_policy_state(self.agent_state(), self.resolver)
        if not before.action_mask[selected.value]:
            raise ValueError("Offline action is masked by the Capability Resolver")
        arguments = self.parser.arguments_for(selected, self._argument_context(selected))
        authorized = self.safety_gate.authorize(self.agent_state(), selected.tool_name, arguments)
        observation = execute_tool(self.gateway, authorized.tool_name, authorized.arguments)
        self.remaining_budget -= observation.cost
        self.steps += 1
        self.completed_actions.add(authorized.tool_name)
        self.history.append(ToolCallRecord(authorized.tool_name, authorized.arguments))
        self.observations[authorized.tool_name] = observation.payload

        self.done = self._should_stop(authorized.tool_name)
        reward = -0.1 * observation.cost
        if self.done:
            reward += 1.0 if self._resolved_root_cause() == self.scenario.hidden_root_cause else -1.0
        after = build_policy_state(self.agent_state(), self.resolver)
        public_observation = {
            "action": authorized.tool_name,
            "evidence_type": observation.evidence_type,
            "summary": observation.summary,
            "payload": observation.payload,
        }
        return OfflineStep(after.vector, after.action_mask, public_observation, reward, self.done)

    def _should_stop(self, action: str) -> bool:
        if action == "check_sample_ratio":
            mismatch = bool(self.observations[action].get("mismatch"))
            comparison = self.observations["get_experiment_summary"]["comparison"]
            if mismatch or (not comparison["significant"] and abs(comparison["relative_change"]) < 0.05):
                return True
        correlation_actions = {
            "list_recent_releases",
            "search_user_feedback",
            "check_business_events",
            "search_runbooks",
        }
        observed_correlation = len(self.completed_actions.intersection(correlation_actions))
        return self.steps >= self.max_steps or self.remaining_budget <= 0.5 or observed_correlation >= 3

    def _resolved_root_cause(self) -> str:
        allocation = self.observations.get("check_sample_ratio", {})
        if allocation.get("mismatch"):
            return "sample_ratio_mismatch"
        comparison = self.observations.get("get_experiment_summary", {}).get("comparison", {})
        if comparison and not comparison.get("significant") and abs(comparison.get("relative_change", 0.0)) < 0.05:
            return "normal_fluctuation"
        releases = self.observations.get("list_recent_releases", {}).get("items", [])
        slices = self.observations.get("slice_metrics", {}).get("items", [])
        if releases and slices:
            return "android_payment_regression"
        business = self.observations.get("check_business_events", {}).get("items", [])
        signal_types = {item.get("signal_type") for item in business}
        if "inventory" in signal_types:
            return "inventory_depletion"
        if "telemetry" in signal_types:
            return "telemetry_loss"
        if "channel" in signal_types:
            return "channel_mix_shift"
        return "needs_human_analysis"

    def _argument_context(self, action: DiagnosticAction) -> PolicyArgumentContext:
        prior = [item for item in self.history if item.tool_name == action.tool_name]
        if action is DiagnosticAction.SLICE_METRICS:
            used = {str(item.arguments.get("dimension", "")) for item in prior}
            dimension = next(
                (item for item in ("platform", "app_version", "channel", "region") if item not in used),
                "platform",
            )
            return PolicyArgumentContext(slice_dimension=dimension)
        return PolicyArgumentContext(hours=min(168, 6 * (len(prior) + 1)))


def _candidate_actions(step: OfflineStep, environment: OfflineTrainingEnvironment) -> list[DiagnosticAction]:
    candidates = [action for action in DiagnosticAction if step.action_mask[action.value]]
    fresh = [action for action in candidates if action.tool_name not in environment.completed_actions]
    return fresh or candidates


def collect_offline_dataset(
    *,
    split: str,
    episodes: int,
    behavior: str = "mixed",
    seed: int = 0,
) -> OfflineDataset:
    if episodes < 1:
        raise ValueError("episodes must be positive")
    if behavior not in {"checklist", "random", "mixed"}:
        raise ValueError(f"Unknown offline behavior: {behavior}")
    rng = Random(seed)
    transitions: list[OfflineTransition] = []
    episode_seeds: list[int] = []
    scenario_types = list(ScenarioType)
    preference = (
        DiagnosticAction.GET_SUMMARY,
        DiagnosticAction.QUERY_FUNNEL_METRICS,
        DiagnosticAction.CHECK_SAMPLE_RATIO,
        DiagnosticAction.SLICE_METRICS,
        DiagnosticAction.LIST_RELEASES,
        DiagnosticAction.CHECK_BUSINESS_EVENTS,
        DiagnosticAction.SEARCH_FEEDBACK,
        DiagnosticAction.SEARCH_RUNBOOKS,
    )
    for episode in range(episodes):
        episode_seed = split_seed(split, episode)
        episode_seeds.append(episode_seed)
        scenario = generate_scenario(
            scenario_types[episode % len(scenario_types)],
            seed=episode_seed,
            split=split,
        )
        environment = OfflineTrainingEnvironment(scenario)
        current = environment.reset()
        selected_behavior = behavior
        if behavior == "mixed":
            selected_behavior = "checklist" if episode % 2 == 0 else "random"
        while not current.done:
            candidates = _candidate_actions(current, environment)
            if selected_behavior == "random":
                action = rng.choice(candidates)
            else:
                action = next(item for item in preference if item in candidates)
            next_step = environment.step(action)
            transitions.append(
                OfflineTransition(
                    trajectory_id=f"{split}:{episode_seed}",
                    step_index=environment.steps - 1,
                    state=current.state,
                    action_mask=current.action_mask,
                    action=action,
                    reward=next_step.reward,
                    next_state=next_step.state,
                    next_action_mask=next_step.action_mask,
                    done=next_step.done,
                    episode_seed=episode_seed,
                )
            )
            current = next_step
    metadata = {
        "state_schema_version": STATE_SCHEMA_VERSION,
        "action_schema_version": ACTION_SCHEMA_VERSION,
        "state_features": list(STATE_FEATURE_NAMES),
        "action_names": list(ACTION_NAMES),
        "source": "offline_synthetic_training_environment",
    }
    return OfflineDataset(split, tuple(transitions), tuple(episode_seeds), metadata)


def validate_offline_dataset(dataset: OfflineDataset) -> dict[str, Any]:
    if dataset.metadata.get("state_schema_version") != STATE_SCHEMA_VERSION:
        raise ValueError("Offline dataset state schema is incompatible")
    if dataset.metadata.get("action_schema_version") != ACTION_SCHEMA_VERSION:
        raise ValueError("Offline dataset action schema is incompatible")
    if dataset.metadata.get("state_features") != list(STATE_FEATURE_NAMES):
        raise ValueError("Offline dataset state features are incompatible")
    if dataset.metadata.get("action_names") != list(ACTION_NAMES):
        raise ValueError("Offline dataset action names are incompatible")
    expected_steps: dict[str, int] = {}
    for transition in dataset.transitions:
        if len(transition.state) != len(STATE_FEATURE_NAMES):
            raise ValueError("Offline transition has an incompatible state vector")
        if len(transition.next_state) != len(STATE_FEATURE_NAMES):
            raise ValueError("Offline transition has an incompatible next-state vector")
        if len(transition.action_mask) != len(ACTION_NAMES):
            raise ValueError("Offline transition has an incompatible action mask")
        if len(transition.next_action_mask) != len(ACTION_NAMES):
            raise ValueError("Offline transition has an incompatible next-action mask")
        if not transition.action_mask[transition.action.value]:
            raise ValueError("Offline transition selected a masked action")
        expected = expected_steps.setdefault(transition.trajectory_id, 0)
        if transition.step_index != expected:
            raise ValueError("Offline trajectory step indexes are not contiguous")
        expected_steps[transition.trajectory_id] = expected + 1
        if transition.done and any(transition.next_action_mask):
            raise ValueError("Terminal offline transition still exposes candidate actions")
    return {
        "mode": "schema-dry-run",
        "state_schema_version": STATE_SCHEMA_VERSION,
        "action_schema_version": ACTION_SCHEMA_VERSION,
        "trajectories": len(expected_steps),
        "transitions": len(dataset.transitions),
    }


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


def train_iql(
    dataset: OfflineDataset,
    *,
    config: IQLConfig | None = None,
) -> tuple[IQLPolicy, IQLTrainingMetrics]:
    config = config or IQLConfig()
    if not dataset.transitions:
        raise ValueError("Offline dataset is empty")
    validate_offline_dataset(dataset)
    torch.manual_seed(config.seed)
    np.random.seed(config.seed)
    torch.set_num_threads(1)
    states = torch.tensor(np.asarray([item.state for item in dataset.transitions]), dtype=torch.float32)
    actions = torch.tensor([item.action.value for item in dataset.transitions], dtype=torch.long)
    rewards = torch.tensor([item.reward for item in dataset.transitions], dtype=torch.float32)
    next_states = torch.tensor(np.asarray([item.next_state for item in dataset.transitions]), dtype=torch.float32)
    masks = torch.tensor(np.asarray([item.action_mask for item in dataset.transitions]), dtype=torch.bool)
    dones = torch.tensor([item.done for item in dataset.transitions], dtype=torch.float32)
    q_network = _MLP(len(STATE_FEATURE_NAMES), len(ACTION_NAMES), config.hidden_dimension)
    value_network = _MLP(len(STATE_FEATURE_NAMES), 1, config.hidden_dimension)
    actor = _MLP(len(STATE_FEATURE_NAMES), len(ACTION_NAMES), config.hidden_dimension)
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
            with torch.no_grad():
                target = rewards[indices] + config.gamma * (1.0 - dones[indices]) * value_network(
                    next_states[indices]
                ).squeeze(1)
            q_values = q_network(states[indices]).gather(1, actions[indices].unsqueeze(1)).squeeze(1)
            q_loss = F.mse_loss(q_values, target)
            detached_q = q_values.detach()
            values = value_network(states[indices]).squeeze(1)
            difference = detached_q - values
            expectile_weight = torch.where(difference > 0, config.expectile, 1.0 - config.expectile)
            value_loss = (expectile_weight * difference.square()).mean()
            with torch.no_grad():
                advantage = detached_q - value_network(states[indices]).squeeze(1)
                actor_weight = torch.exp(config.advantage_temperature * advantage).clamp(max=100.0)
            logits = actor(states[indices]).masked_fill(~masks[indices], float("-inf"))
            behavior_loss = F.cross_entropy(logits, actions[indices], reduction="none")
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
    policy = IQLPolicy(hidden_dimension=config.hidden_dimension)
    policy.actor.load_state_dict(actor.state_dict())
    policy.actor.eval()
    return policy, IQLTrainingMetrics(len(dataset.transitions), config.epochs, final_loss)
