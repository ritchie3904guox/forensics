from __future__ import annotations

from dataclasses import replace

import pytest

from app.experiment_domain import FunnelCounts, ScenarioType
from app.investigation_agent import (
    ContextEnvelope,
    InvestigationAgent,
    InvestigationPhase,
    tools_for_phase,
)
from app.simulator import generate_scenario, generate_scenario_suite


def test_each_phase_exposes_only_its_minimum_tool_set() -> None:
    assert tools_for_phase(InvestigationPhase.TRIAGE) == {
        "get_experiment_summary",
        "query_funnel_metrics",
    }
    assert tools_for_phase(InvestigationPhase.DATA_QUALITY) == {"check_sample_ratio"}
    assert tools_for_phase(InvestigationPhase.SEGMENTATION) == {"slice_metrics"}
    assert tools_for_phase(InvestigationPhase.CORRELATION) == {
        "list_recent_releases",
        "search_user_feedback",
        "check_business_events",
        "search_runbooks",
    }
    assert tools_for_phase(InvestigationPhase.RESOLUTION) == set()


@pytest.mark.parametrize(
    ("scenario_type", "expected_root_cause"),
    [
        (ScenarioType.NORMAL_FLUCTUATION, "normal_fluctuation"),
        (ScenarioType.SAMPLE_RATIO_MISMATCH, "sample_ratio_mismatch"),
        (ScenarioType.ANDROID_PAYMENT_REGRESSION, "android_payment_regression"),
        (ScenarioType.CHANNEL_MIX_SHIFT, "channel_mix_shift"),
        (ScenarioType.TELEMETRY_LOSS, "telemetry_loss"),
        (ScenarioType.INVENTORY_DEPLETION, "inventory_depletion"),
    ],
)
def test_heuristic_agent_diagnoses_all_synthetic_scenarios(
    scenario_type: ScenarioType,
    expected_root_cause: str,
) -> None:
    scenario = generate_scenario(scenario_type, seed=3300 + list(ScenarioType).index(scenario_type), split="test")

    result = InvestigationAgent().run(scenario)

    assert result.root_cause == expected_root_cause
    assert result.steps
    assert all(step.action in tools_for_phase(step.phase) for step in result.steps)
    assert len({step.sequence for step in result.steps}) == len(result.steps)
    assert result.budget_remaining >= 0


def test_risky_recommendation_stops_for_approval_without_execution() -> None:
    scenario = generate_scenario(ScenarioType.ANDROID_PAYMENT_REGRESSION, seed=3401, split="test")

    result = InvestigationAgent().run(scenario)

    assert result.status == "awaiting_approval"
    assert result.proposed_action == "rollback_release"
    assert result.action_executed is False
    assert {evidence.evidence_type for evidence in result.evidence} >= {"metric", "release"}


def test_independent_correlation_tools_share_a_parallel_batch() -> None:
    scenario = generate_scenario(ScenarioType.ANDROID_PAYMENT_REGRESSION, seed=3403, split="test")

    result = InvestigationAgent().run(scenario)
    correlation_steps = [step for step in result.steps if step.phase == InvestigationPhase.CORRELATION]

    assert {step.action for step in correlation_steps} == {
        "list_recent_releases",
        "search_user_feedback",
        "check_business_events",
    }
    assert len({step.batch_id for step in correlation_steps}) == 1


def test_normal_fluctuation_finishes_without_high_risk_action() -> None:
    scenario = generate_scenario(ScenarioType.NORMAL_FLUCTUATION, seed=3402, split="test")

    result = InvestigationAgent().run(scenario)

    assert result.status == "completed"
    assert result.proposed_action == "continue_observation"
    assert result.action_executed is False
    assert [step.action for step in result.steps] == ["get_experiment_summary", "check_sample_ratio"]


def test_context_envelope_compacts_old_observations_but_keeps_evidence_ids() -> None:
    envelope = ContextEnvelope(evidence_character_budget=80)
    envelope.add_evidence("ev_1", "metric", "A" * 70)
    envelope.add_evidence("ev_2", "release", "B" * 70)

    payload = envelope.for_policy()

    assert payload["evidence_ids"] == ["ev_1", "ev_2"]
    assert len(payload["evidence_summary"]) <= 80
    assert "A" * 70 not in payload["evidence_summary"]


def test_agent_adds_rag_only_when_structured_evidence_is_inconclusive() -> None:
    base = generate_scenario(ScenarioType.NORMAL_FLUCTUATION, seed=3410, split="test")
    unexplained = replace(
        base,
        treatment=FunnelCounts(
            exposures=base.treatment.exposures,
            clicks=base.treatment.clicks,
            add_to_carts=base.treatment.add_to_carts,
            orders=base.treatment.orders,
            payments=420,
        ),
    )

    result = InvestigationAgent().run(unexplained)

    assert result.root_cause == "needs_human_analysis"
    assert result.steps[-1].action == "search_runbooks"
    assert result.evidence[-1].evidence_type == "runbook"
    assert result.evidence[-1].payload["retrieval_strategy"] == (
        "metadata+bm25+dense+rrf+lightweight_rerank"
    )
