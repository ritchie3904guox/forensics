from __future__ import annotations

from pathlib import Path

import pytest
from sqlalchemy import func, select

from app.experiment_store import (
    AlertRecord,
    EvidenceRecord,
    ExperimentStore,
    InvestigationRecord,
    ModelDecisionRecord,
)
from app.investigation_ledger import (
    InvalidEvidenceReferenceError,
    InvalidInvestigationTransitionError,
    InvestigationLedger,
    InvestigationLifecycle,
    InvestigationReasoningPhase,
    OptimisticLockError,
)


def make_ledger(tmp_path: Path) -> tuple[ExperimentStore, InvestigationLedger, str]:
    store = ExperimentStore(f"sqlite:///{(tmp_path / 'ledger.db').as_posix()}")
    store.init_schema()
    store.seed_synthetic_if_empty()
    with store.session_factory() as db:
        alert_id = db.scalar(select(AlertRecord.id).order_by(AlertRecord.id))
    assert alert_id is not None
    investigation = store.create_investigation(
        alert_id=alert_id,
        actor_id="user_analyst",
        idempotency_key="ledger-test",
        policy="llm",
    )
    return store, InvestigationLedger(store), investigation.id


def test_lifecycle_transitions_keep_reasoning_phase_separate(tmp_path: Path) -> None:
    store, ledger, investigation_id = make_ledger(tmp_path)

    running = ledger.transition(
        investigation_id,
        to_status=InvestigationLifecycle.RUNNING,
        expected_version=1,
        reasoning_phase=InvestigationReasoningPhase.PREFLIGHT,
    )
    needs_human = ledger.transition(
        investigation_id,
        to_status=InvestigationLifecycle.NEEDS_HUMAN,
        expected_version=running.version,
        reasoning_phase=InvestigationReasoningPhase.ADAPTIVE_INVESTIGATION,
    )
    resumed = ledger.transition(
        investigation_id,
        to_status=InvestigationLifecycle.RUNNING,
        expected_version=needs_human.version,
    )

    assert resumed.status == InvestigationLifecycle.RUNNING
    assert resumed.reasoning_phase == InvestigationReasoningPhase.ADAPTIVE_INVESTIGATION
    with pytest.raises(InvalidInvestigationTransitionError):
        ledger.transition(
            investigation_id,
            to_status=InvestigationLifecycle.PENDING,
            expected_version=resumed.version,
        )

    assert store.get_investigation(investigation_id).status == InvestigationLifecycle.RUNNING


def test_evidence_is_append_only_and_model_references_must_belong_to_investigation(tmp_path: Path) -> None:
    _, ledger, investigation_id = make_ledger(tmp_path)
    first = ledger.append_evidence(
        investigation_id,
        evidence_type="metric",
        source_type="tool_observation",
        action_name="slice_metrics",
        action_arguments={"dimension": "platform"},
        observation="Android payment conversion fell below control.",
        summary="Android is the most affected platform.",
        payload={"platform": "android"},
    )
    second = ledger.append_evidence(
        investigation_id,
        evidence_type="metric",
        source_type="tool_observation",
        action_name="slice_metrics",
        action_arguments={"dimension": "platform"},
        observation="Android payment conversion remained below control.",
        summary="Repeated observation remains independently auditable.",
        payload={"platform": "android", "repeat": True},
    )

    assert first.id != second.id
    assert first.observation != second.observation
    decision = ledger.append_model_decision(
        investigation_id,
        decision_type="call_tool",
        current_focus="Validate the Android regression.",
        reason_summary="The model decision is an audit field, not a tool observation.",
        supporting_evidence_ids=[first.id, second.id],
        conflicting_evidence_ids=[],
    )
    assert decision.supporting_evidence_ids == [first.id, second.id]

    with pytest.raises(InvalidEvidenceReferenceError):
        ledger.append_model_decision(
            investigation_id,
            decision_type="synthesize",
            current_focus="Invalid citation",
            reason_summary="References must be owned by this investigation.",
            supporting_evidence_ids=["ev_missing"],
            conflicting_evidence_ids=[],
        )


def test_transition_uses_optimistic_locking(tmp_path: Path) -> None:
    _, ledger, investigation_id = make_ledger(tmp_path)

    ledger.transition(
        investigation_id,
        to_status=InvestigationLifecycle.RUNNING,
        expected_version=1,
    )

    with pytest.raises(OptimisticLockError):
        ledger.transition(
            investigation_id,
            to_status=InvestigationLifecycle.NEEDS_HUMAN,
            expected_version=1,
        )


def test_demo_reset_explicitly_removes_new_investigation_ledger_records(tmp_path: Path) -> None:
    store, ledger, investigation_id = make_ledger(tmp_path)
    evidence = ledger.append_evidence(
        investigation_id,
        evidence_type="metric",
        source_type="tool_observation",
        action_name="get_experiment_summary",
        action_arguments={},
        observation="The treatment conversion rate decreased.",
        summary="Initial metric observation.",
        payload={},
    )
    ledger.append_model_decision(
        investigation_id,
        decision_type="continue",
        current_focus="Preflight",
        reason_summary="Continue with data quality validation.",
        supporting_evidence_ids=[evidence.id],
        conflicting_evidence_ids=[],
    )
    ledger.append_hypothesis(
        investigation_id,
        code="android_payment_regression",
        statement="Android payment conversion regressed after a release.",
        confidence=0.6,
    )
    ledger.create_context_snapshot(
        investigation_id,
        payload={"evidence_ids": [evidence.id], "remaining_budget": 10.0},
    )

    assert store.reset_demo() == 6
    with store.session_factory() as db:
        assert db.scalar(select(func.count()).select_from(InvestigationRecord)) == 0
        assert db.scalar(select(func.count()).select_from(EvidenceRecord)) == 0
        assert db.scalar(select(func.count()).select_from(ModelDecisionRecord)) == 0
