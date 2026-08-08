from __future__ import annotations

import inspect
from pathlib import Path

import pytest
import torch

import app.agentic_rl as runtime_rl
import experiments.agentic_rl.offline as offline_rl
from app.agentic_rl import (
    ACTION_NAMES,
    ACTION_SCHEMA_VERSION,
    CHECKPOINT_FORMAT_VERSION,
    STATE_SCHEMA_VERSION,
    ControlledToolArgumentParser,
    DiagnosticAction,
    IQLPolicy,
    IncompatibleCheckpointError,
    PolicyArgumentContext,
    build_policy_state,
)
from app.investigation_ledger import InvestigationLifecycle, InvestigationReasoningPhase
from app.tool_registry import (
    ALL_TOOL_PERMISSIONS,
    AgentState,
    CapabilityResolver,
    InvestigationAuditPhase,
    ToolCallRecord,
    default_tool_registry,
)
from experiments.agentic_rl.offline import collect_offline_dataset, validate_offline_dataset


def state(
    *,
    audit_phase: InvestigationAuditPhase,
    reasoning_phase: InvestigationReasoningPhase,
    completed: set[str],
    needed: set[str],
    budget: float = 8.0,
    history: tuple[ToolCallRecord, ...] = (),
) -> AgentState:
    return AgentState(
        lifecycle=InvestigationLifecycle.RUNNING,
        reasoning_phase=reasoning_phase,
        audit_phase=audit_phase,
        completed_actions=frozenset(completed),
        needed_evidence_types=frozenset(needed),
        remaining_budget=budget,
        permissions=ALL_TOOL_PERMISSIONS,
        tool_history=history,
    )


def test_runtime_policy_module_has_no_training_environment_or_oracle_reward_dependency() -> None:
    runtime_source = inspect.getsource(runtime_rl).lower()
    offline_source = inspect.getsource(offline_rl).lower()

    assert "syntheticscenario" not in runtime_source
    assert "generate_scenario" not in runtime_source
    assert "hidden_root_cause" not in runtime_source
    assert "reward" not in runtime_source
    assert "experiments.agentic_rl" not in runtime_source
    assert "hidden_root_cause" in offline_source
    assert "reward" in offline_source


def test_rl_action_space_exactly_matches_model_callable_read_only_tools() -> None:
    registry_names = tuple(
        spec.name
        for spec in default_tool_registry().catalog()
        if spec.model_callable and spec.read_only
    )

    assert ACTION_NAMES == registry_names
    assert {action.tool_name for action in DiagnosticAction} == set(registry_names)
    assert "query_funnel_metrics" in ACTION_NAMES
    assert not {"approve", "pause_variant", "rollback_release", "escalate", "finalize"} & set(ACTION_NAMES)


def test_action_mask_comes_from_capability_resolver_and_masks_actor_logits() -> None:
    governed = state(
        audit_phase=InvestigationAuditPhase.DATA_QUALITY,
        reasoning_phase=InvestigationReasoningPhase.PREFLIGHT,
        completed={"get_experiment_summary"},
        needed={"allocation"},
    )
    encoded = build_policy_state(governed, CapabilityResolver(default_tool_registry()))
    policy = IQLPolicy(hidden_dimension=8)
    with torch.no_grad():
        for parameter in policy.actor.parameters():
            parameter.zero_()
        policy.actor.network[-1].bias[DiagnosticAction.SEARCH_RUNBOOKS.value] = 100.0

    selected = policy.select_action(encoded.vector, encoded.action_mask)

    assert [ACTION_NAMES[index] for index, allowed in enumerate(encoded.action_mask) if allowed] == [
        "check_sample_ratio"
    ]
    assert selected is DiagnosticAction.CHECK_SAMPLE_RATIO


def test_runtime_policy_uses_controlled_arguments_then_runtime_safety_gate() -> None:
    governed = state(
        audit_phase=InvestigationAuditPhase.SEGMENTATION,
        reasoning_phase=InvestigationReasoningPhase.ADAPTIVE_INVESTIGATION,
        completed={"get_experiment_summary", "check_sample_ratio"},
        needed={"segment"},
    )
    policy = IQLPolicy(hidden_dimension=8)
    context = PolicyArgumentContext(slice_dimension="region")

    authorized = policy.select_tool(governed, arguments=context)

    assert authorized.tool_name == "slice_metrics"
    assert authorized.arguments == {"dimension": "region"}
    assert ControlledToolArgumentParser().arguments_for(
        DiagnosticAction.LIST_RELEASES,
        PolicyArgumentContext(hours=12, platform="android"),
    ) == {"hours": 12, "platform": "android"}


def test_checkpoint_metadata_rejects_legacy_and_schema_incompatible_weights(tmp_path: Path) -> None:
    policy = IQLPolicy(hidden_dimension=8)
    target = tmp_path / "policy.pt"
    policy.save(target)
    payload = torch.load(target, map_location="cpu", weights_only=True)

    assert payload["metadata"] == policy.checkpoint_metadata()
    assert payload["metadata"]["format_version"] == CHECKPOINT_FORMAT_VERSION
    assert payload["metadata"]["state_schema_version"] == STATE_SCHEMA_VERSION
    assert payload["metadata"]["action_schema_version"] == ACTION_SCHEMA_VERSION
    assert IQLPolicy.load(target).checkpoint_metadata() == policy.checkpoint_metadata()

    legacy = tmp_path / "legacy.pt"
    torch.save(
        {
            "state_dimension": len(payload["metadata"]["state_features"]),
            "action_dimension": len(ACTION_NAMES),
            "hidden_dimension": 8,
            "actor_state_dict": policy.actor.state_dict(),
        },
        legacy,
    )
    with pytest.raises(IncompatibleCheckpointError, match="legacy|metadata"):
        IQLPolicy.load(legacy)

    incompatible = tmp_path / "incompatible.pt"
    payload["metadata"]["action_schema_version"] = "obsolete-action-space"
    torch.save(payload, incompatible)
    with pytest.raises(IncompatibleCheckpointError, match="action schema"):
        IQLPolicy.load(incompatible)


def test_offline_trajectory_carries_state_and_next_action_masks_without_oracle_leakage() -> None:
    train = collect_offline_dataset(split="train", episodes=8, behavior="mixed", seed=7)
    test = collect_offline_dataset(split="test", episodes=8, behavior="mixed", seed=7)

    assert train.transitions
    assert train.metadata["state_schema_version"] == STATE_SCHEMA_VERSION
    assert train.metadata["action_schema_version"] == ACTION_SCHEMA_VERSION
    assert validate_offline_dataset(train)["mode"] == "schema-dry-run"
    assert set(train.episode_seeds).isdisjoint(test.episode_seeds)
    step_indexes: dict[str, list[int]] = {}
    for transition in train.transitions:
        assert len(transition.state) == len(train.metadata["state_features"])
        assert len(transition.action_mask) == len(ACTION_NAMES)
        assert transition.action_mask[transition.action.value] is True
        assert len(transition.next_action_mask) == len(ACTION_NAMES)
        assert "hidden_root_cause" not in transition.__dict__
        assert "oracle" not in transition.__dict__
        step_indexes.setdefault(transition.trajectory_id, []).append(transition.step_index)
    assert all(indexes == list(range(len(indexes))) for indexes in step_indexes.values())
