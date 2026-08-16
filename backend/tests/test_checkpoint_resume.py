from __future__ import annotations

from collections import deque

import pytest
from sqlalchemy import select

from app.adaptive_orchestrator import (
    AdaptiveInvestigationOrchestrator,
    CheckpointPersistenceError,
    FinalizerDecision,
    InvestigationRuntimeCheckpoint,
    PlannerDecision,
    PlannerToolCall,
)
from app.experiment_domain import ScenarioType
from app.experiment_store import InvestigationCheckpointRecord, OutboxEventRecord
from app.investigation_service import InvestigationService
from app.outbox import OutboxDispatcher
from app.policy_runtime import InvestigationPolicyRouter
from app.simulator import generate_scenario


def _call_business_events() -> PlannerDecision:
    return PlannerDecision(
        decision_type="call_tool",
        current_focus="Check concurrent business and telemetry events.",
        hypothesis_updates=[],
        tool_call=PlannerToolCall(
            name="check_business_events",
            arguments={"hours": 6},
            expected_signal="A concurrent event that explains the metric regression.",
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


class ScriptedRuntime:
    def __init__(self, plans: tuple[PlannerDecision, ...]) -> None:
        self.plans = deque(plans)
        self.plan_calls = 0
        self.finalize_calls = 0

    def plan(self, **_kwargs) -> PlannerDecision:
        self.plan_calls += 1
        return self.plans.popleft()

    def finalize(self, **_kwargs) -> FinalizerDecision:
        self.finalize_calls += 1
        return _finalizer()


class CrashOnceAtStage:
    def __init__(self, stage: str) -> None:
        self.stage = stage
        self.checkpoint: InvestigationRuntimeCheckpoint | None = None
        self.crashed = False

    def __call__(self, checkpoint: InvestigationRuntimeCheckpoint) -> None:
        self.checkpoint = checkpoint
        if checkpoint.stage == self.stage and not self.crashed:
            self.crashed = True
            raise RuntimeError(f"simulated crash after {self.stage}")


@pytest.mark.parametrize(
    ("crash_stage", "resume_plans", "expected_resume_plan_calls", "expected_resume_finalize_calls"),
    [
        ("planner_decided", (_finish(),), 1, 1),
        ("tool_completed", (_finish(),), 1, 1),
        ("finalizer_decided", (), 0, 0),
    ],
)
def test_runtime_resumes_exactly_without_replaying_completed_work(
    crash_stage: str,
    resume_plans: tuple[PlannerDecision, ...],
    expected_resume_plan_calls: int,
    expected_resume_finalize_calls: int,
) -> None:
    scenario = generate_scenario(ScenarioType.TELEMETRY_LOSS, seed=7701, split="test")
    initial = ScriptedRuntime((_call_business_events(), _finish()))
    crash = CrashOnceAtStage(crash_stage)

    with pytest.raises(CheckpointPersistenceError):
        AdaptiveInvestigationOrchestrator(initial).run(
            scenario,
            checkpoint_callback=crash,
        )

    assert crash.checkpoint is not None
    budget_at_crash = crash.checkpoint.budget_remaining
    resumed = ScriptedRuntime(resume_plans)
    result = AdaptiveInvestigationOrchestrator(resumed).run(
        scenario,
        resume_checkpoint=crash.checkpoint,
    )

    assert result.status == "completed"
    assert [step.action for step in result.steps] == [
        "get_experiment_summary",
        "check_sample_ratio",
        "check_business_events",
    ]
    assert len({step.sequence for step in result.steps}) == len(result.steps)
    assert result.budget_remaining <= budget_at_crash
    assert resumed.plan_calls == expected_resume_plan_calls
    assert resumed.finalize_calls == expected_resume_finalize_calls


def test_completed_checkpoint_replays_no_model_or_tool_work() -> None:
    scenario = generate_scenario(ScenarioType.TELEMETRY_LOSS, seed=7702, split="test")
    checkpoints: list[InvestigationRuntimeCheckpoint] = []
    runtime = ScriptedRuntime((_call_business_events(), _finish()))
    original = AdaptiveInvestigationOrchestrator(runtime).run(
        scenario,
        checkpoint_callback=checkpoints.append,
    )
    completed = checkpoints[-1]
    replay_runtime = ScriptedRuntime(())

    replayed = AdaptiveInvestigationOrchestrator(replay_runtime).run(
        scenario,
        resume_checkpoint=completed,
    )

    assert completed.stage == "completed"
    assert replayed == original
    assert replay_runtime.plan_calls == 0
    assert replay_runtime.finalize_calls == 0


def test_service_persists_checkpoint_and_resumes_after_process_restart(experiment_store) -> None:
    alert = experiment_store.list_alerts()[4]
    investigation = experiment_store.create_investigation(
        alert.id,
        "user_analyst",
        "checkpoint-process-restart",
        "llm",
    )
    crash = CrashOnceAtStage("planner_decided")
    initial_runtime = ScriptedRuntime((_call_business_events(), _finish()))
    initial_service = InvestigationService(
        experiment_store,
        policy_router=InvestigationPolicyRouter(llm_policy=initial_runtime),
        checkpoint_observer=crash,
    )

    with pytest.raises(CheckpointPersistenceError):
        initial_service.run_if_needed(investigation.id)

    with experiment_store.session_factory() as db:
        stored = db.get(InvestigationCheckpointRecord, investigation.id)
        assert stored is not None
        assert stored.stage == "planner_decided"
        assert stored.status == "active"
        assert stored.step_sequence == 2
        assert stored.model_decision_sequence == 1

    resumed_runtime = ScriptedRuntime((_finish(),))
    resumed_service = InvestigationService(
        experiment_store,
        policy_router=InvestigationPolicyRouter(llm_policy=resumed_runtime),
    )
    detail = resumed_service.run_if_needed(investigation.id)

    assert detail["status"] == "completed"
    assert [step["action"] for step in detail["steps"]] == [
        "get_experiment_summary",
        "check_sample_ratio",
        "check_business_events",
    ]
    assert resumed_runtime.plan_calls == 1
    with experiment_store.session_factory() as db:
        stored = db.get(InvestigationCheckpointRecord, investigation.id)
        assert stored is not None
        assert stored.stage == "completed"
        assert stored.status == "completed"
        assert stored.resume_count == 1


def test_outbox_retry_loads_the_durable_checkpoint(experiment_store) -> None:
    alert = experiment_store.list_alerts()[4]
    investigation = experiment_store.create_investigation(
        alert.id,
        "user_analyst",
        "checkpoint-outbox-retry",
        "llm",
    )
    crashing_service = InvestigationService(
        experiment_store,
        policy_router=InvestigationPolicyRouter(
            llm_policy=ScriptedRuntime((_call_business_events(), _finish()))
        ),
        checkpoint_observer=CrashOnceAtStage("tool_completed"),
    )

    with pytest.raises(CheckpointPersistenceError):
        OutboxDispatcher(experiment_store, crashing_service).dispatch_pending(
            aggregate_id=investigation.id
        )

    with experiment_store.session_factory() as db:
        outbox = db.scalar(
            select(OutboxEventRecord).where(
                OutboxEventRecord.aggregate_id == investigation.id
            )
        )
        assert outbox is not None
        outbox_id = outbox.id
        assert outbox.status == "pending"
        assert outbox.attempts == 1

    resumed_runtime = ScriptedRuntime((_finish(),))
    resumed_service = InvestigationService(
        experiment_store,
        policy_router=InvestigationPolicyRouter(llm_policy=resumed_runtime),
    )
    assert OutboxDispatcher(experiment_store, resumed_service).dispatch_pending(
        aggregate_id=investigation.id
    ) >= 1

    detail = experiment_store.investigation_detail(investigation.id)
    assert detail is not None
    assert detail["status"] == "completed"
    assert [step["action"] for step in detail["steps"]] == [
        "get_experiment_summary",
        "check_sample_ratio",
        "check_business_events",
    ]
    assert resumed_runtime.plan_calls == 1
    with experiment_store.session_factory() as db:
        outbox = db.get(OutboxEventRecord, outbox_id)
        assert outbox is not None
        assert outbox.status == "published"
        assert outbox.attempts == 2
