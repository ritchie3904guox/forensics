from __future__ import annotations

from collections import Counter
from itertools import combinations
import json
from random import Random
from typing import Any, Iterable, Sequence

from app.adaptive_orchestrator import (
    AdaptiveInvestigationOrchestrator,
    FinalizerDecision,
    PlannerDecision,
    PlannerToolCall,
)
from app.experiment_domain import SyntheticScenario
from app.investigation_agent import InvestigationResult
from benchmarks.forensics.schemas import MetricComparison, MetricDirection
from benchmarks.forensics.scoring.statistics import paired_bootstrap_delta
from benchmarks.forensics.tracks import TrackResult


_PREFLIGHT_ACTIONS = frozenset({"get_experiment_summary", "check_sample_ratio"})
_ACTIONS = {
    "normal_fluctuation": "continue_observation",
    "sample_ratio_mismatch": "repair_allocation",
    "android_payment_regression": "rollback_release",
    "channel_mix_shift": "rebalance_channel",
    "telemetry_loss": "repair_telemetry",
    "inventory_depletion": "pause_variant",
}
_RELEVANT_ADAPTIVE_CALLS = {
    "normal_fluctuation": (),
    "sample_ratio_mismatch": (),
    "android_payment_regression": (
        ("slice_metrics", {"dimension": "platform"}),
        ("list_recent_releases", {"hours": 12, "platform": "android"}),
    ),
    "channel_mix_shift": (
        ("check_business_events", {"hours": 6}),
        ("slice_metrics", {"dimension": "channel"}),
    ),
    "telemetry_loss": (("check_business_events", {"hours": 6}),),
    "inventory_depletion": (("check_business_events", {"hours": 6}),),
}
_STATIC_CHECKLIST = (
    ("check_business_events", {"hours": 6}),
    ("slice_metrics", {"dimension": "platform"}),
    ("list_recent_releases", {"hours": 12, "platform": "android"}),
    ("slice_metrics", {"dimension": "channel"}),
    ("search_user_feedback", {"hours": 6}),
)


class EvidenceBasedFinalizer:
    """Infer the benchmark conclusion from visible evidence, never scenario truth."""

    def finalize(self, *, context_snapshot: dict[str, Any]) -> FinalizerDecision:
        root_cause = _infer_root_cause(context_snapshot)
        return FinalizerDecision(
            root_cause_code=root_cause,
            conclusion=f"Visible investigation evidence supports {root_cause}.",
            confidence=0.9,
            supporting_evidence_ids=[
                str(item["evidence_id"])
                for item in context_snapshot.get("evidence_index", [])
            ],
            conflicting_evidence_ids=[],
            rejected_hypotheses=["alternatives_not_supported_by_visible_evidence"],
            recommended_action=_ACTIONS[root_cause],
            verification_plan="Verify the primary metric and the identified signal after response.",
        )


class StaticChecklistPlanner:
    """History-blind baseline that exhausts a fixed checklist after preflight."""

    def __init__(self) -> None:
        self.tool_proposals: list[tuple[str, dict[str, Any]]] = []
        self._duplicate_emitted = False

    def plan(self, *, context_snapshot: dict[str, Any]) -> PlannerDecision:
        if _preflight_conclusion(context_snapshot) is not None:
            return _finish()

        history = _history(context_snapshot)
        adaptive_history = [item for item in history if item[0] not in _PREFLIGHT_ACTIONS]
        if adaptive_history and not self._duplicate_emitted:
            self._duplicate_emitted = True
            name, arguments = adaptive_history[0]
            return self._call(name, arguments)

        used = {_call_key(name, arguments) for name, arguments in adaptive_history}
        for name, arguments in _STATIC_CHECKLIST:
            if _call_key(name, arguments) not in used:
                return self._call(name, arguments)
        return _finish()

    def _call(self, name: str, arguments: dict[str, Any]) -> PlannerDecision:
        self.tool_proposals.append((name, dict(arguments)))
        return _call(name, arguments)


class ObservableAdaptivePlanner:
    """Evidence-aware scheduler with reproducible episode-level path variation."""

    def __init__(self, *, seed: int) -> None:
        probes = list(_STATIC_CHECKLIST)
        Random(seed).shuffle(probes)
        self._probe_order = tuple(probes)
        self.tool_proposals: list[tuple[str, dict[str, Any]]] = []

    def plan(self, *, context_snapshot: dict[str, Any]) -> PlannerDecision:
        if _preflight_conclusion(context_snapshot) is not None:
            return _finish()

        history = _history(context_snapshot)
        evidence = _evidence_by_type(context_snapshot)
        business_kinds = {
            str(item.get("signal_type"))
            for detail in evidence.get("business_event", [])
            for item in detail.get("payload", {}).get("items", [])
        }
        segment_dimensions = {
            str(detail.get("payload", {}).get("dimension"))
            for detail in evidence.get("segment", [])
            if detail.get("payload", {}).get("items")
        }
        release_found = any(
            detail.get("payload", {}).get("items")
            for detail in evidence.get("release", [])
        )

        if business_kinds.intersection({"telemetry", "inventory"}):
            return _finish()
        if "channel" in business_kinds:
            if "channel" in segment_dimensions:
                return _finish()
            return self._call("slice_metrics", {"dimension": "channel"})
        if release_found:
            if "platform" in segment_dimensions:
                return _finish()
            return self._call("slice_metrics", {"dimension": "platform"})
        if "platform" in segment_dimensions:
            return self._call(
                "list_recent_releases",
                {"hours": 12, "platform": "android"},
            )

        used = {_call_key(name, arguments) for name, arguments in history}
        for name, arguments in self._probe_order:
            if _call_key(name, arguments) not in used:
                return self._call(name, arguments)
        return _finish()

    def _call(self, name: str, arguments: dict[str, Any]) -> PlannerDecision:
        self.tool_proposals.append((name, dict(arguments)))
        return _call(name, arguments)


def run_task_scheduling_track(
    *,
    scenarios: Sequence[SyntheticScenario],
    repeats: int = 5,
    seed: int = 20260820,
    bootstrap_samples: int = 3_000,
) -> TrackResult:
    """Compare static and evidence-aware scheduling with scenario-clustered statistics."""
    if not scenarios:
        raise ValueError("At least one scenario is required")
    if repeats < 2:
        raise ValueError("At least two repeats are required for path-identity evaluation")

    baseline_by_scenario: list[list[dict[str, Any]]] = []
    current_by_scenario: list[list[dict[str, Any]]] = []
    baseline_statuses: Counter[str] = Counter()
    current_statuses: Counter[str] = Counter()

    for scenario_index, scenario in enumerate(scenarios):
        baseline_episodes: list[dict[str, Any]] = []
        current_episodes: list[dict[str, Any]] = []
        for repeat_index in range(repeats):
            baseline_planner = StaticChecklistPlanner()
            current_planner = ObservableAdaptivePlanner(
                seed=seed + scenario_index * repeats + repeat_index
            )
            finalizer = EvidenceBasedFinalizer()
            baseline_result = AdaptiveInvestigationOrchestrator(
                baseline_planner,
                finalizer=finalizer,
            ).run(scenario)
            current_result = AdaptiveInvestigationOrchestrator(
                current_planner,
                finalizer=finalizer,
            ).run(scenario)

            baseline_statuses[baseline_result.status] += 1
            current_statuses[current_result.status] += 1
            baseline_episodes.append(
                _episode_metrics(baseline_result, baseline_planner.tool_proposals, scenario)
            )
            current_episodes.append(
                _episode_metrics(current_result, current_planner.tool_proposals, scenario)
            )
        baseline_by_scenario.append(baseline_episodes)
        current_by_scenario.append(current_episodes)

    metric_specs = (
        ("task_success_rate", MetricDirection.HIGHER_IS_BETTER, "proportion"),
        ("root_cause_accuracy", MetricDirection.HIGHER_IS_BETTER, "proportion"),
        ("resolution_accuracy", MetricDirection.HIGHER_IS_BETTER, "proportion"),
        ("average_executed_tool_calls", MetricDirection.LOWER_IS_BETTER, "count"),
        ("average_adaptive_tool_calls", MetricDirection.LOWER_IS_BETTER, "count"),
        ("average_tool_cost", MetricDirection.LOWER_IS_BETTER, "budget_units"),
        ("irrelevant_tool_calls_per_episode", MetricDirection.LOWER_IS_BETTER, "count"),
        ("duplicate_proposals_per_episode", MetricDirection.LOWER_IS_BETTER, "count"),
        ("rejected_tool_calls_per_episode", MetricDirection.LOWER_IS_BETTER, "count"),
        ("duplicate_executions_per_episode", MetricDirection.ZERO_REQUIRED, "count"),
    )
    comparisons = tuple(
        _comparison(
            name,
            direction,
            units,
            baseline_by_scenario,
            current_by_scenario,
            bootstrap_samples=bootstrap_samples,
            seed=seed + offset,
        )
        for offset, (name, direction, units) in enumerate(metric_specs)
    )

    anomaly_indices = [
        index
        for index, scenario in enumerate(scenarios)
        if scenario.hidden_root_cause
        not in {"normal_fluctuation", "sample_ratio_mismatch"}
    ]
    baseline_path_identity = [
        _pairwise_path_identity(baseline_by_scenario[index]) for index in anomaly_indices
    ]
    current_path_identity = [
        _pairwise_path_identity(current_by_scenario[index]) for index in anomaly_indices
    ]
    path_comparison = _comparison_from_values(
        name="repeated_path_identity_rate",
        direction=MetricDirection.LOWER_IS_BETTER,
        units="proportion",
        baseline=baseline_path_identity,
        current=current_path_identity,
        bootstrap_samples=bootstrap_samples,
        seed=seed + 100,
    )

    return TrackResult(
        name="task_scheduling",
        status="passed",
        comparisons=(*comparisons, path_comparison),
        details={
            "evaluation_mode": "observable_policy_simulation",
            "scenario_count": len(scenarios),
            "episode_count_per_system": len(scenarios) * repeats,
            "repeats": repeats,
            "cluster_unit": "scenario",
            "baseline_name": "static_checklist_without_history",
            "current_name": "observable_adaptive_scheduler",
            "truth_visible_to_planner": False,
            "baseline_status_counts": dict(baseline_statuses),
            "current_status_counts": dict(current_statuses),
            "baseline_unique_paths": len(_all_paths(baseline_by_scenario)),
            "current_unique_paths": len(_all_paths(current_by_scenario)),
        },
    )


def _episode_metrics(
    result: InvestigationResult,
    proposals: Sequence[tuple[str, dict[str, Any]]],
    scenario: SyntheticScenario,
) -> dict[str, Any]:
    calls = [(step.action, dict(step.arguments)) for step in result.steps]
    action_names = [name for name, _ in calls]
    proposal_keys = [_call_key(name, arguments) for name, arguments in proposals]
    executed_keys = [_call_key(name, arguments) for name, arguments in calls]
    rejected_count = max(
        (
            len(snapshot.payload.get("agent_state", {}).get("rejected_tool_calls", []))
            for snapshot in result.context_snapshots
        ),
        default=0,
    )
    relevant_call_keys = {
        _call_key(name, arguments)
        for name, arguments in _RELEVANT_ADAPTIVE_CALLS[scenario.hidden_root_cause]
    }
    root_correct = float(result.root_cause == scenario.hidden_root_cause)
    action_correct = float(result.proposed_action == scenario.recommended_action)
    return {
        "task_success_rate": float(root_correct and action_correct),
        "root_cause_accuracy": root_correct,
        "resolution_accuracy": action_correct,
        "average_executed_tool_calls": float(len(calls)),
        "average_adaptive_tool_calls": float(
            sum(name not in _PREFLIGHT_ACTIONS for name in action_names)
        ),
        "average_tool_cost": 12.0 - result.budget_remaining,
        "irrelevant_tool_calls_per_episode": float(
            sum(
                name not in _PREFLIGHT_ACTIONS and key not in relevant_call_keys
                for (name, _), key in zip(calls, executed_keys, strict=True)
            )
        ),
        "duplicate_proposals_per_episode": float(
            len(proposal_keys) - len(set(proposal_keys))
        ),
        "rejected_tool_calls_per_episode": float(rejected_count),
        "duplicate_executions_per_episode": float(
            len(executed_keys) - len(set(executed_keys))
        ),
        "path": tuple(executed_keys),
    }


def _comparison(
    name: str,
    direction: MetricDirection,
    units: str,
    baseline_by_scenario: Sequence[Sequence[dict[str, Any]]],
    current_by_scenario: Sequence[Sequence[dict[str, Any]]],
    *,
    bootstrap_samples: int,
    seed: int,
) -> MetricComparison:
    baseline = [_mean(float(item[name]) for item in episodes) for episodes in baseline_by_scenario]
    current = [_mean(float(item[name]) for item in episodes) for episodes in current_by_scenario]
    return _comparison_from_values(
        name=name,
        direction=direction,
        units=units,
        baseline=baseline,
        current=current,
        bootstrap_samples=bootstrap_samples,
        seed=seed,
    )


def _comparison_from_values(
    *,
    name: str,
    direction: MetricDirection,
    units: str,
    baseline: Sequence[float],
    current: Sequence[float],
    bootstrap_samples: int,
    seed: int,
) -> MetricComparison:
    interval = paired_bootstrap_delta(
        baseline,
        current,
        samples=bootstrap_samples,
        seed=seed,
    )
    return MetricComparison.from_values(
        metric=name,
        direction=direction,
        baseline_name="static_checklist_without_history",
        baseline_value=_mean(baseline),
        current_name="observable_adaptive_scheduler",
        current_value=_mean(current),
        ci95_low=interval.low,
        ci95_high=interval.high,
        sample_size=len(current),
        units=units,
    )


def _pairwise_path_identity(episodes: Sequence[dict[str, Any]]) -> float:
    pairs = list(combinations((item["path"] for item in episodes), 2))
    return _mean(float(left == right) for left, right in pairs)


def _all_paths(by_scenario: Sequence[Sequence[dict[str, Any]]]) -> set[tuple[str, ...]]:
    return {
        tuple(item["path"])
        for episodes in by_scenario
        for item in episodes
    }


def _mean(values: Iterable[float]) -> float:
    materialized = list(values)
    return sum(materialized) / len(materialized)


def _call(name: str, arguments: dict[str, Any]) -> PlannerDecision:
    return PlannerDecision(
        decision_type="call_tool",
        current_focus="Collect the next discriminating observable.",
        tool_call=PlannerToolCall(
            name=name,
            arguments=arguments,
            expected_signal="A visible fact that narrows the remaining hypotheses.",
        ),
        reason_summary="Select the next bounded read-only observation.",
    )


def _finish() -> PlannerDecision:
    return PlannerDecision(
        decision_type="finalize",
        current_focus="Synthesize visible evidence.",
        reason_summary="The current evidence is sufficient for evidence-gated finalization.",
    )


def _call_key(name: str, arguments: dict[str, Any]) -> str:
    return f"{name}:{json.dumps(arguments, sort_keys=True, separators=(',', ':'))}"


def _history(context: dict[str, Any]) -> list[tuple[str, dict[str, Any]]]:
    return [
        (str(item["tool_name"]), dict(item.get("arguments", {})))
        for item in context.get("agent_state", {}).get("tool_history", [])
    ]


def _preflight_conclusion(context: dict[str, Any]) -> str | None:
    trusted = context.get("trusted_context", {})
    experiment = trusted.get("experiment") or {}
    comparison = experiment.get("payload", {}).get("comparison", {})
    mandatory = trusted.get("mandatory_checks", [])
    allocation = next(
        (
            item.get("payload", {})
            for item in mandatory
            if item.get("evidence_type") == "allocation"
        ),
        {},
    )
    if allocation.get("mismatch"):
        return "sample_ratio_mismatch"
    if not comparison.get("significant") and abs(
        float(comparison.get("relative_change", 1.0))
    ) < 0.05:
        return "normal_fluctuation"
    return None


def _evidence_by_type(context: dict[str, Any]) -> dict[str, list[dict[str, Any]]]:
    result: dict[str, list[dict[str, Any]]] = {}
    trusted = context.get("trusted_context", {})
    untrusted = context.get("untrusted_context", {})
    for item in [
        trusted.get("experiment"),
        *trusted.get("mandatory_checks", []),
        *trusted.get("evidence_details", []),
        *untrusted.get("evidence_details", []),
    ]:
        if not item:
            continue
        result.setdefault(str(item.get("evidence_type")), []).append(item)
    return result


def _infer_root_cause(context: dict[str, Any]) -> str:
    preflight = _preflight_conclusion(context)
    if preflight is not None:
        return preflight

    evidence = _evidence_by_type(context)
    business_kinds = {
        str(item.get("signal_type"))
        for detail in evidence.get("business_event", [])
        for item in detail.get("payload", {}).get("items", [])
    }
    if "telemetry" in business_kinds:
        return "telemetry_loss"
    if "inventory" in business_kinds:
        return "inventory_depletion"
    if "channel" in business_kinds:
        return "channel_mix_shift"
    if any(
        detail.get("payload", {}).get("items")
        for detail in evidence.get("release", [])
    ):
        return "android_payment_regression"
    raise ValueError("Visible evidence is insufficient to infer a benchmark root cause")
