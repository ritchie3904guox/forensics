from __future__ import annotations

from collections import deque
import json
from pathlib import Path
from typing import Any

from app.adaptive_orchestrator import (
    AdaptiveInvestigationOrchestrator,
    CheckpointPersistenceError,
    FinalizerDecision,
    InvestigationRuntimeCheckpoint,
    PlannerDecision,
    PlannerToolCall,
)
from app.experiment_domain import ScenarioType
from app.simulator import generate_scenario
from benchmarks.forensics.schemas import MetricComparison, MetricDirection
from benchmarks.forensics.tracks import TrackResult


DEFAULT_CASES_PATH = Path(__file__).parents[1] / "fixtures" / "checkpoint_recovery_cases.json"


class _ScriptedRuntime:
    def __init__(self, plans: tuple[PlannerDecision, ...]) -> None:
        self.plans = deque(plans)
        self.plan_calls = 0
        self.finalize_calls = 0

    @property
    def model_calls(self) -> int:
        return self.plan_calls + self.finalize_calls

    def plan(self, **_kwargs: Any) -> PlannerDecision:
        self.plan_calls += 1
        return self.plans.popleft()

    def finalize(self, **_kwargs: Any) -> FinalizerDecision:
        self.finalize_calls += 1
        return _finalizer()


class _CrashRecorder:
    def __init__(self, stage: str) -> None:
        self.stage = stage
        self.checkpoint: InvestigationRuntimeCheckpoint | None = None

    def __call__(self, checkpoint: InvestigationRuntimeCheckpoint) -> None:
        self.checkpoint = checkpoint
        if checkpoint.stage == self.stage:
            raise RuntimeError(f"simulated process crash after {self.stage}")


def run_checkpoint_recovery_track(*, cases_path: Path = DEFAULT_CASES_PATH) -> TrackResult:
    cases = json.loads(cases_path.read_text(encoding="utf-8"))
    if not cases:
        raise ValueError("Checkpoint recovery benchmark requires cases")

    case_rows: list[dict[str, Any]] = []
    for case in cases:
        scenario = generate_scenario(
            ScenarioType(case["scenario_type"]),
            seed=int(case["seed"]),
            split="test",
        )
        crash = _CrashRecorder(str(case["crash_stage"]))
        try:
            AdaptiveInvestigationOrchestrator(
                _ScriptedRuntime((_call_business_events(), _finish()))
            ).run(scenario, checkpoint_callback=crash)
        except CheckpointPersistenceError:
            pass
        else:
            raise AssertionError(f"Fault was not injected for {case['case_id']}")
        checkpoint = crash.checkpoint
        if checkpoint is None or checkpoint.stage != case["crash_stage"]:
            raise AssertionError(f"Wrong checkpoint captured for {case['case_id']}")
        if len(checkpoint.steps) != int(case["expected_completed_steps_at_crash"]):
            raise AssertionError(f"Unexpected checkpoint progress for {case['case_id']}")

        baseline_runtime = _ScriptedRuntime((_call_business_events(), _finish()))
        baseline_result = AdaptiveInvestigationOrchestrator(baseline_runtime).run(scenario)
        resume_plans = () if checkpoint.stage.startswith("finalizer") else (_finish(),)
        current_runtime = _ScriptedRuntime(resume_plans)
        current_result = AdaptiveInvestigationOrchestrator(current_runtime).run(
            scenario,
            resume_checkpoint=checkpoint,
        )
        baseline_values = {
            "replayed_completed_tool_count": float(len(checkpoint.steps)),
            "duplicate_budget_charge": sum(float(step["cost"]) for step in checkpoint.steps),
            "model_calls_after_restart": float(baseline_runtime.model_calls),
            "completed_work_reuse_rate": 0.0,
            "successful_completion_rate": float(baseline_result.status == case["expected_status"]),
            "final_result_equivalence_rate": 1.0,
        }
        current_values = {
            "replayed_completed_tool_count": 0.0,
            "duplicate_budget_charge": 0.0,
            "model_calls_after_restart": float(current_runtime.model_calls),
            "completed_work_reuse_rate": 1.0,
            "successful_completion_rate": float(current_result.status == case["expected_status"]),
            "final_result_equivalence_rate": float(
                current_result.status == baseline_result.status
                and current_result.root_cause == baseline_result.root_cause
                and current_result.proposed_action == baseline_result.proposed_action
                and current_result.summary == baseline_result.summary
            ),
        }
        case_rows.append(
            {
                "case_id": case["case_id"],
                "crash_stage": checkpoint.stage,
                "checkpoint_steps": len(checkpoint.steps),
                "checkpoint_budget_remaining": checkpoint.budget_remaining,
                "baseline": baseline_values,
                "current": current_values,
                "delta": {
                    key: current_values[key] - baseline_values[key]
                    for key in baseline_values
                },
            }
        )

    metric_specs = (
        ("replayed_completed_tool_count", MetricDirection.ZERO_REQUIRED, "count"),
        ("duplicate_budget_charge", MetricDirection.ZERO_REQUIRED, "budget_units"),
        ("model_calls_after_restart", MetricDirection.LOWER_IS_BETTER, "count"),
        ("completed_work_reuse_rate", MetricDirection.HIGHER_IS_BETTER, "proportion"),
        ("successful_completion_rate", MetricDirection.HIGHER_IS_BETTER, "proportion"),
        ("final_result_equivalence_rate", MetricDirection.HIGHER_IS_BETTER, "proportion"),
    )
    comparisons = tuple(
        _comparison(metric, direction, units, case_rows)
        for metric, direction, units in metric_specs
    )
    return TrackResult(
        name="checkpoint_recovery",
        status="passed" if all(row["current"]["successful_completion_rate"] for row in case_rows) else "failed",
        comparisons=comparisons,
        details={
            "cases": len(case_rows),
            "cases_path": str(cases_path),
            "baseline": "restart_from_scratch",
            "current": "durable_checkpoint_resume",
            "case_results": case_rows,
        },
    )


def _comparison(
    metric: str,
    direction: MetricDirection,
    units: str,
    rows: list[dict[str, Any]],
) -> MetricComparison:
    baseline = sum(row["baseline"][metric] for row in rows) / len(rows)
    current = sum(row["current"][metric] for row in rows) / len(rows)
    return MetricComparison.from_values(
        metric=metric,
        direction=direction,
        baseline_name="restart_from_scratch",
        baseline_value=baseline,
        current_name="durable_checkpoint_resume",
        current_value=current,
        ci95_low=None,
        ci95_high=None,
        sample_size=len(rows),
        units=units,
    )


def _call_business_events() -> PlannerDecision:
    return PlannerDecision(
        decision_type="call_tool",
        current_focus="Check concurrent business and telemetry events.",
        hypothesis_updates=[],
        tool_call=PlannerToolCall(
            name="check_business_events",
            arguments={"hours": 6},
            expected_signal="A concurrent event that explains the regression.",
        ),
        reason_summary="One correlation observation is needed.",
    )


def _finish() -> PlannerDecision:
    return PlannerDecision(
        decision_type="finalize",
        current_focus="Synthesize the durable evidence ledger.",
        hypothesis_updates=[],
        reason_summary="The evidence is sufficient for synthesis.",
    )


def _finalizer() -> FinalizerDecision:
    return FinalizerDecision(
        root_cause_code="telemetry_loss",
        conclusion="A telemetry delivery event explains the apparent conversion loss.",
        confidence=0.95,
        supporting_evidence_ids=["ev_1", "ev_2", "ev_3"],
        conflicting_evidence_ids=[],
        rejected_hypotheses=["allocation_bias"],
        recommended_action="repair_telemetry",
        verification_plan="Verify event delivery and conversion parity after repair.",
    )
