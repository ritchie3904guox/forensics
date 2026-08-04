from __future__ import annotations

from app.experiment_domain import ScenarioType
from app.simulator import generate_scenario, generate_scenario_suite, split_seed


def test_same_seed_generates_identical_public_scenario() -> None:
    first = generate_scenario(ScenarioType.ANDROID_PAYMENT_REGRESSION, seed=3107, split="test")
    second = generate_scenario(ScenarioType.ANDROID_PAYMENT_REGRESSION, seed=3107, split="test")

    assert first.public_payload() == second.public_payload()
    assert first.treatment.payments < first.control.payments


def test_scenario_suite_covers_all_six_failure_families() -> None:
    suite = generate_scenario_suite("validation")

    assert {scenario.scenario_type for scenario in suite} == set(ScenarioType)
    assert len({scenario.id for scenario in suite}) == 6


def test_hidden_root_cause_never_appears_in_agent_payload() -> None:
    scenario = generate_scenario(ScenarioType.INVENTORY_DEPLETION, seed=2209, split="validation")
    payload = scenario.public_payload()

    assert scenario.hidden_root_cause == "inventory_depletion"
    assert "hidden_root_cause" not in payload
    assert "inventory_depletion" not in str(payload)


def test_train_validation_and_test_seed_ranges_do_not_overlap() -> None:
    train = {split_seed("train", index) for index in range(100)}
    validation = {split_seed("validation", index) for index in range(100)}
    test = {split_seed("test", index) for index in range(100)}

    assert train.isdisjoint(validation)
    assert train.isdisjoint(test)
    assert validation.isdisjoint(test)


def test_normal_fluctuation_has_no_high_risk_action() -> None:
    scenario = generate_scenario(ScenarioType.NORMAL_FLUCTUATION, seed=3011, split="test")

    assert scenario.recommended_action == "continue_observation"
    assert abs(scenario.treatment.payment_rate - scenario.control.payment_rate) < 0.01
