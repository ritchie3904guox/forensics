from __future__ import annotations

from collections import Counter, deque
from contextlib import contextmanager
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any, Iterator

from sqlalchemy import delete, select

import app.adaptive_orchestrator as orchestrator_module
from app.adaptive_orchestrator import (
    CheckpointPersistenceError,
    FinalizerDecision,
    InvestigationRuntimeCheckpoint,
    PlannerDecision,
    PlannerToolCall,
)
from app.experiment_store import (
    AlertRecord,
    ContextSnapshotRecord,
    EvidenceRecord,
    ExperimentStore,
    InvestigationCheckpointRecord,
    InvestigationEventRecord,
    InvestigationRecord,
    InvestigationStepRecord,
    ModelDecisionRecord,
    OutboxEventRecord,
    ScenarioTruthRecord,
)
from app.investigation_service import InvestigationService
from app.outbox import OutboxDispatcher
from app.policy_runtime import InvestigationPolicyRouter
from benchmarks.forensics.schemas import MetricComparison, MetricDirection
from benchmarks.forensics.tracks import TrackResult


DEFAULT_CASES_PATH = Path(__file__).parents[1] / "fixtures" / "checkpoint_recovery_cases.json"


class _ScriptedRuntime:
    """Deterministic model double; counters are observations, not fixture metrics."""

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


class _CrashAfterDurableCheckpoint:
    """Crash after InvestigationService has committed the requested checkpoint."""

    def __init__(self, stage: str) -> None:
        self.stage = stage
        self.crashed = False

    def __call__(self, checkpoint: InvestigationRuntimeCheckpoint) -> None:
        if checkpoint.stage == self.stage and not self.crashed:
            self.crashed = True
            raise RuntimeError(f"simulated worker crash after durable {self.stage}")


@contextmanager
def _record_tool_executions() -> Iterator[list[dict[str, Any]]]:
    """Observe actual production tool-executor calls made by one worker run."""

    original = orchestrator_module.execute_tool
    calls: list[dict[str, Any]] = []

    def observed(gateway: Any, tool_name: str, arguments: dict[str, Any]):
        observation = original(gateway, tool_name, arguments)
        calls.append(
            {
                "tool_name": tool_name,
                "arguments": dict(arguments),
                "cost": float(observation.cost),
            }
        )
        return observation

    orchestrator_module.execute_tool = observed
    try:
        yield calls
    finally:
        orchestrator_module.execute_tool = original


def run_checkpoint_recovery_track(
    *,
    cases_path: Path = DEFAULT_CASES_PATH,
    database_path: Path | None = None,
) -> TrackResult:
    """Exercise durable recovery through Store, Outbox and InvestigationService.

    The default SQLite database keeps the track deterministic and self-contained.
    It must not be reported as a container-level MySQL/Celery/Redis benchmark.
    """

    cases = json.loads(cases_path.read_text(encoding="utf-8"))
    if not cases:
        raise ValueError("Checkpoint recovery benchmark requires cases")

    if database_path is not None:
        return _run_track(cases, database_path)
    with TemporaryDirectory(
        prefix="forensics-checkpoint-",
        ignore_cleanup_errors=True,
    ) as temporary_directory:
        return _run_track(cases, Path(temporary_directory) / "checkpoint-recovery.db")


def _run_track(cases: list[dict[str, Any]], database_path: Path) -> TrackResult:
    database_url = f"sqlite+pysqlite:///{database_path.as_posix()}"
    store = ExperimentStore(database_url)
    store.init_schema()
    store.seed_synthetic_if_empty()
    alert_ids = _alert_ids_by_root_cause(store)

    case_rows: list[dict[str, Any]] = []
    for case in cases:
        case_id = str(case["case_id"])
        crash_stage = str(case["crash_stage"])
        scenario_type = str(case["scenario_type"])
        alert_id = alert_ids[scenario_type]

        reference = _run_uninterrupted(
            database_url,
            alert_id=alert_id,
            idempotency_key=f"{case_id}-reference",
        )
        baseline = _run_after_fault(
            database_url,
            alert_id=alert_id,
            idempotency_key=f"{case_id}-baseline",
            crash_stage=crash_stage,
            keep_checkpoint=False,
        )
        current = _run_after_fault(
            database_url,
            alert_id=alert_id,
            idempotency_key=f"{case_id}-current",
            crash_stage=crash_stage,
            keep_checkpoint=True,
        )

        for values in (baseline, current):
            values["successful_completion_rate"] = float(
                values["detail"]["status"] == case["expected_status"]
            )
            values["final_result_equivalence_rate"] = float(
                _canonical_result(values["detail"]) == _canonical_result(reference["detail"])
            )

        case_rows.append(
            {
                "case_id": case_id,
                "scenario_type": scenario_type,
                "crash_stage": crash_stage,
                "reference": _public_flow_metrics(reference),
                "baseline": _public_flow_metrics(baseline),
                "current": _public_flow_metrics(current),
                "delta": {
                    metric: float(current[metric]) - float(baseline[metric])
                    for metric in _METRIC_SPECS
                },
            }
        )

    comparisons = tuple(
        _comparison(metric, direction, units, case_rows)
        for metric, (direction, units) in _METRIC_SPECS.items()
    )
    current_by_metric = {item.metric: item.current_value for item in comparisons}
    zero_gates = {"replayed_completed_tool_count", "duplicate_budget_charge"}
    one_gates = {
        "successful_completion_rate",
        "final_result_equivalence_rate",
        "outbox_retry_recovery_rate",
        "audit_trace_completeness",
        "audit_sequence_accuracy",
        "audit_final_state_consistency",
    }
    passed = all(current_by_metric[metric] == 0.0 for metric in zero_gates) and all(
        current_by_metric[metric] == 1.0 for metric in one_gates
    )
    store.engine.dispose()
    return TrackResult(
        name="checkpoint_recovery",
        status="passed" if passed else "failed",
        comparisons=comparisons,
        details={
            "cases": len(case_rows),
            "scenario_types": sorted({row["scenario_type"] for row in case_rows}),
            "crash_stages": sorted({row["crash_stage"] for row in case_rows}),
            "database_backend": "sqlite",
            "execution_path": ["ExperimentStore", "OutboxDispatcher", "InvestigationService"],
            "fault_semantics": "new Store and Service instances after a post-commit checkpoint crash",
            "tool_metric_source": "observed execute_tool calls before and after restart",
            "audit_metric_source": "final checkpoint reconciled with normalized ledger and events",
            "model_runtime": "deterministic scripted planner/finalizer",
            "baseline": "durable outbox retry after deleting the committed checkpoint",
            "current": "durable outbox retry with the committed checkpoint",
            "case_results": case_rows,
        },
    )


_METRIC_SPECS: dict[str, tuple[MetricDirection, str]] = {
    "replayed_completed_tool_count": (MetricDirection.ZERO_REQUIRED, "count"),
    "duplicate_budget_charge": (MetricDirection.ZERO_REQUIRED, "budget_units"),
    "model_calls_after_restart": (MetricDirection.LOWER_IS_BETTER, "count"),
    "completed_work_reuse_rate": (MetricDirection.HIGHER_IS_BETTER, "proportion"),
    "successful_completion_rate": (MetricDirection.HIGHER_IS_BETTER, "proportion"),
    "final_result_equivalence_rate": (MetricDirection.HIGHER_IS_BETTER, "proportion"),
    "outbox_retry_recovery_rate": (MetricDirection.HIGHER_IS_BETTER, "proportion"),
    "audit_trace_completeness": (MetricDirection.HIGHER_IS_BETTER, "proportion"),
    "audit_sequence_accuracy": (MetricDirection.HIGHER_IS_BETTER, "proportion"),
    "audit_final_state_consistency": (MetricDirection.HIGHER_IS_BETTER, "proportion"),
}


def _run_uninterrupted(
    database_url: str,
    *,
    alert_id: str,
    idempotency_key: str,
) -> dict[str, Any]:
    store = ExperimentStore(database_url)
    investigation = store.create_investigation(alert_id, "user_analyst", idempotency_key, "llm")
    runtime = _ScriptedRuntime((_call_business_events(), _finish()))
    service = InvestigationService(
        store,
        policy_router=InvestigationPolicyRouter(llm_policy=runtime),
    )
    with _record_tool_executions() as calls:
        OutboxDispatcher(store, service).dispatch_pending(aggregate_id=investigation.id)
    detail = store.investigation_detail(investigation.id)
    assert detail is not None
    audit = _audit_metrics(store, investigation.id)
    store.engine.dispose()
    return {
        "detail": detail,
        "model_calls_after_restart": float(runtime.model_calls),
        "tool_calls": calls,
        **audit,
    }


def _run_after_fault(
    database_url: str,
    *,
    alert_id: str,
    idempotency_key: str,
    crash_stage: str,
    keep_checkpoint: bool,
) -> dict[str, Any]:
    initial_store = ExperimentStore(database_url)
    investigation = initial_store.create_investigation(
        alert_id,
        "user_analyst",
        idempotency_key,
        "llm",
    )
    initial_runtime = _ScriptedRuntime((_call_business_events(), _finish()))
    crashing_service = InvestigationService(
        initial_store,
        policy_router=InvestigationPolicyRouter(llm_policy=initial_runtime),
        checkpoint_observer=_CrashAfterDurableCheckpoint(crash_stage),
    )
    with _record_tool_executions() as calls_before_restart:
        try:
            OutboxDispatcher(initial_store, crashing_service).dispatch_pending(
                aggregate_id=investigation.id
            )
        except CheckpointPersistenceError:
            pass
        else:
            raise AssertionError(f"Fault was not injected after {crash_stage}")

    with initial_store.session_factory() as db:
        checkpoint = db.get(InvestigationCheckpointRecord, investigation.id)
        outbox = db.scalar(
            select(OutboxEventRecord).where(
                OutboxEventRecord.aggregate_id == investigation.id,
                OutboxEventRecord.event_type == "investigation.requested",
            )
        )
        if checkpoint is None or checkpoint.stage != crash_stage:
            raise AssertionError(f"Durable checkpoint missing at {crash_stage}")
        if outbox is None or outbox.status != "pending" or outbox.attempts != 1:
            raise AssertionError("Outbox was not pending after the injected failure")
        completed_signatures = Counter(
            _tool_signature(str(step["action"]), dict(step.get("arguments", {})))
            for step in checkpoint.payload["steps"]
        )
        completed_step_count = len(checkpoint.payload["steps"])
    initial_store.engine.dispose()

    restarted_store = ExperimentStore(database_url)
    if not keep_checkpoint:
        with restarted_store.session_factory.begin() as db:
            db.execute(
                delete(InvestigationCheckpointRecord).where(
                    InvestigationCheckpointRecord.investigation_id == investigation.id
                )
            )
            db.execute(
                delete(InvestigationEventRecord).where(
                    InvestigationEventRecord.investigation_id == investigation.id,
                    InvestigationEventRecord.event_type == "investigation.checkpointed",
                )
            )

    resume_plans = (
        (() if crash_stage.startswith("finalizer") else (_finish(),))
        if keep_checkpoint
        else (_call_business_events(), _finish())
    )
    resumed_runtime = _ScriptedRuntime(resume_plans)
    resumed_service = InvestigationService(
        restarted_store,
        policy_router=InvestigationPolicyRouter(llm_policy=resumed_runtime),
    )
    with _record_tool_executions() as calls_after_restart:
        OutboxDispatcher(restarted_store, resumed_service).dispatch_pending(
            aggregate_id=investigation.id
        )

    replayed_calls = _replayed_calls(calls_after_restart, completed_signatures)
    detail = restarted_store.investigation_detail(investigation.id)
    assert detail is not None
    with restarted_store.session_factory() as db:
        outbox = db.scalar(
            select(OutboxEventRecord).where(
                OutboxEventRecord.aggregate_id == investigation.id,
                OutboxEventRecord.event_type == "investigation.requested",
            )
        )
        outbox_recovered = bool(
            outbox is not None and outbox.status == "published" and outbox.attempts == 2
        )
    audit = _audit_metrics(restarted_store, investigation.id)
    restarted_store.engine.dispose()

    replay_count = len(replayed_calls)
    return {
        "detail": detail,
        "checkpoint_stage": crash_stage,
        "completed_step_count_at_crash": completed_step_count,
        "initial_tool_calls": calls_before_restart,
        "resume_tool_calls": calls_after_restart,
        "replayed_completed_tool_count": float(replay_count),
        "duplicate_budget_charge": sum(float(call["cost"]) for call in replayed_calls),
        "model_calls_after_restart": float(resumed_runtime.model_calls),
        "completed_work_reuse_rate": (
            1.0 - min(replay_count, completed_step_count) / completed_step_count
            if completed_step_count
            else 1.0
        ),
        "outbox_retry_recovery_rate": float(outbox_recovered),
        **audit,
    }


def _audit_metrics(store: ExperimentStore, investigation_id: str) -> dict[str, float]:
    with store.session_factory() as db:
        checkpoint = db.get(InvestigationCheckpointRecord, investigation_id)
        investigation = db.get(InvestigationRecord, investigation_id)
        steps = list(
            db.scalars(
                select(InvestigationStepRecord)
                .where(InvestigationStepRecord.investigation_id == investigation_id)
                .order_by(InvestigationStepRecord.sequence)
            )
        )
        evidence = list(
            db.scalars(
                select(EvidenceRecord).where(EvidenceRecord.investigation_id == investigation_id)
            )
        )
        decisions = list(
            db.scalars(
                select(ModelDecisionRecord)
                .where(ModelDecisionRecord.investigation_id == investigation_id)
                .order_by(ModelDecisionRecord.created_at, ModelDecisionRecord.id)
            )
        )
        contexts = list(
            db.scalars(
                select(ContextSnapshotRecord)
                .where(ContextSnapshotRecord.investigation_id == investigation_id)
                .order_by(ContextSnapshotRecord.sequence)
            )
        )
        events = list(
            db.scalars(
                select(InvestigationEventRecord)
                .where(InvestigationEventRecord.investigation_id == investigation_id)
                .order_by(InvestigationEventRecord.id)
            )
        )

    if checkpoint is None or investigation is None or checkpoint.stage != "completed":
        return {
            "audit_trace_completeness": 0.0,
            "audit_sequence_accuracy": 0.0,
            "audit_final_state_consistency": 0.0,
        }

    payload = checkpoint.payload
    expected_steps = list(payload.get("steps", []))
    expected_evidence = list(payload.get("evidence", []))
    expected_decisions = list(payload.get("model_decisions", []))
    expected_contexts = list(payload.get("context_snapshots", []))

    matched_steps = sum(
        index < len(steps)
        and steps[index].sequence == int(item["sequence"])
        and steps[index].action == item["action"]
        and steps[index].arguments == item["arguments"]
        and steps[index].observation == item["observation"]
        for index, item in enumerate(expected_steps)
    )
    evidence_by_suffix = {
        record.id.removeprefix(f"{investigation_id}_"): record for record in evidence
    }
    matched_evidence = sum(
        item["id"] in evidence_by_suffix
        and evidence_by_suffix[item["id"]].evidence_type == item["evidence_type"]
        and evidence_by_suffix[item["id"]].summary == item["summary"]
        and evidence_by_suffix[item["id"]].payload == item["payload"]
        for item in expected_evidence
    )
    decision_by_sequence = {
        int(record.id.rsplit("_", 1)[-1]): record for record in decisions
    }
    matched_decisions = sum(
        int(item["sequence"]) in decision_by_sequence
        and decision_by_sequence[int(item["sequence"])].decision_type == item["decision_type"]
        and decision_by_sequence[int(item["sequence"])].current_focus == item["current_focus"]
        and decision_by_sequence[int(item["sequence"])].reason_summary == item["reason_summary"]
        for item in expected_decisions
    )
    matched_contexts = sum(
        index < len(contexts)
        and contexts[index].sequence == int(item["sequence"])
        and contexts[index].payload.get("persistence_metadata", {}).get("digest") == item["digest"]
        for index, item in enumerate(expected_contexts)
    )

    tool_events = [event for event in events if event.event_type == "tool.completed"]
    model_events = [event for event in events if event.event_type == "model.decision"]
    checkpoint_events = [event for event in events if event.event_type == "investigation.checkpointed"]
    terminal_events = [
        event
        for event in events
        if event.event_type in {
            "investigation.completed",
            "investigation.needs_human",
            "approval.requested",
        }
    ]
    matched_tool_events = sum(
        index < len(tool_events)
        and int(tool_events[index].payload.get("sequence", -1)) == int(item["sequence"])
        and tool_events[index].payload.get("action") == item["action"]
        for index, item in enumerate(expected_steps)
    )
    matched_model_events = sum(
        index < len(model_events)
        and model_events[index].event_key.endswith(f":{int(item['sequence'])}")
        and model_events[index].payload.get("decision_type") == item["decision_type"]
        for index, item in enumerate(expected_decisions)
    )
    terminal_match = int(len(terminal_events) == 1)

    expected_units = (
        len(expected_steps)
        + len(expected_evidence)
        + len(expected_decisions)
        + len(expected_contexts)
        + len(expected_steps)
        + len(expected_decisions)
        + 1
    )
    matched_units = (
        matched_steps
        + matched_evidence
        + matched_decisions
        + matched_contexts
        + matched_tool_events
        + matched_model_events
        + terminal_match
    )

    expected_step_sequences = list(range(1, len(expected_steps) + 1))
    expected_decision_sequences = list(range(1, len(expected_decisions) + 1))
    expected_context_sequences = list(range(1, len(expected_contexts) + 1))
    sequence_accurate = (
        [record.sequence for record in steps] == expected_step_sequences
        and sorted(decision_by_sequence) == expected_decision_sequences
        and [record.sequence for record in contexts] == expected_context_sequences
        and [int(event.payload["sequence"]) for event in tool_events] == expected_step_sequences
        and [int(event.event_key.rsplit(":", 1)[-1]) for event in model_events]
        == expected_decision_sequences
        and [int(event.payload["checkpoint_version"]) for event in checkpoint_events]
        == list(range(1, checkpoint.version + 1))
        and [event.id for event in events] == sorted(event.id for event in events)
    )

    final_result = dict(payload.get("final_result") or {})
    terminal_payload = terminal_events[0].payload if len(terminal_events) == 1 else {}
    final_state_consistent = (
        investigation.status == final_result.get("status")
        and investigation.root_cause == final_result.get("root_cause")
        and investigation.proposed_action == final_result.get("proposed_action")
        and investigation.summary == final_result.get("summary")
        and terminal_payload.get("status", investigation.status) == investigation.status
        and terminal_payload.get("root_cause", investigation.root_cause) == investigation.root_cause
    )
    return {
        "audit_trace_completeness": matched_units / expected_units if expected_units else 1.0,
        "audit_sequence_accuracy": float(sequence_accurate),
        "audit_final_state_consistency": float(final_state_consistent),
    }


def _alert_ids_by_root_cause(store: ExperimentStore) -> dict[str, str]:
    with store.session_factory() as db:
        rows = db.execute(
            select(ScenarioTruthRecord.root_cause, AlertRecord.id).join(
                AlertRecord,
                AlertRecord.experiment_id == ScenarioTruthRecord.experiment_id,
            )
        )
        return {str(root_cause): str(alert_id) for root_cause, alert_id in rows}


def _replayed_calls(
    calls_after_restart: list[dict[str, Any]],
    completed_signatures: Counter[str],
) -> list[dict[str, Any]]:
    remaining = completed_signatures.copy()
    replayed: list[dict[str, Any]] = []
    for call in calls_after_restart:
        signature = _tool_signature(call["tool_name"], call["arguments"])
        if remaining[signature] > 0:
            replayed.append(call)
            remaining[signature] -= 1
    return replayed


def _tool_signature(tool_name: str, arguments: dict[str, Any]) -> str:
    return json.dumps(
        {"tool_name": tool_name, "arguments": arguments},
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    )


def _canonical_result(detail: dict[str, Any]) -> tuple[Any, ...]:
    return (
        detail["status"],
        detail["root_cause"],
        detail["proposed_action"],
        detail["summary"],
    )


def _public_flow_metrics(values: dict[str, Any]) -> dict[str, Any]:
    public = {
        key: value
        for key, value in values.items()
        if key not in {"detail", "tool_calls"}
    }
    public["result"] = {
        "status": values["detail"]["status"],
        "root_cause": values["detail"]["root_cause"],
        "proposed_action": values["detail"]["proposed_action"],
    }
    return public


def _comparison(
    metric: str,
    direction: MetricDirection,
    units: str,
    rows: list[dict[str, Any]],
) -> MetricComparison:
    baseline = sum(float(row["baseline"][metric]) for row in rows) / len(rows)
    current = sum(float(row["current"][metric]) for row in rows) / len(rows)
    return MetricComparison.from_values(
        metric=metric,
        direction=direction,
        baseline_name="restart_from_scratch_after_durable_failure",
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
