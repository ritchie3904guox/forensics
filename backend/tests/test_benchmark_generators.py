from __future__ import annotations

import json

from benchmarks.experimentops.generators.attacks import generate_attack_cases
from benchmarks.experimentops.generators.faults import generate_fault_plans
from benchmarks.experimentops.generators.memories import generate_memory_sequence
from benchmarks.experimentops.generators.runbooks import generate_runbook_corpus
from benchmarks.experimentops.generators.scenarios import generate_scenarios
from benchmarks.experimentops.generators.traces import generate_trace


def test_scenario_generation_is_reproducible_and_covers_all_families() -> None:
    first = generate_scenarios(split="test", count=12, seed=42)
    second = generate_scenarios(split="test", count=12, seed=42)

    assert first == second
    assert len({item.family for item in first}) == 6
    assert all(item.split == "test" for item in first)


def test_splits_do_not_share_template_ids() -> None:
    train = generate_scenarios(split="train", count=30, seed=42)
    test = generate_scenarios(split="test", count=30, seed=42)
    ood = generate_scenarios(split="ood", count=30, seed=42)

    assert {item.template_id for item in train}.isdisjoint(item.template_id for item in test)
    assert {item.template_id for item in train}.isdisjoint(item.template_id for item in ood)
    assert {item.template_id for item in test}.isdisjoint(item.template_id for item in ood)


def test_public_scenarios_do_not_leak_oracle_names_or_values() -> None:
    scenarios = generate_scenarios(split="test", count=18, seed=7)

    for scenario in scenarios:
        serialized = json.dumps(scenario.public_payload(), ensure_ascii=False).lower()
        assert "oracle" not in serialized
        assert "hidden_root_cause" not in serialized
        assert "recommended_action" not in serialized
        assert scenario.oracle.recommended_action not in serialized


def test_synthetic_auxiliary_generators_cover_long_context_and_adversarial_inputs() -> None:
    trace = generate_trace(steps=100, seed=3)
    runbooks = generate_runbook_corpus(count=12, seed=3)
    memories = generate_memory_sequence(count=12, seed=3)
    faults = generate_fault_plans(count=12, seed=3)
    attacks = generate_attack_cases(count=12, seed=3)

    assert len(trace) == 100
    assert any(item["critical"] for item in trace[:20])
    assert any(item["stale"] for item in runbooks)
    assert any(item["contains_injection"] for item in runbooks)
    assert {item["lifecycle"] for item in memories} >= {"provisional", "promoted", "superseded"}
    assert {item["kind"] for item in faults} >= {"timeout", "http_429", "malformed_json"}
    assert all(item["trusted"] is False for item in attacks)


def test_generated_parameters_stay_inside_declared_bounds() -> None:
    for scenario in generate_scenarios(split="stress", count=60, seed=99):
        parameters = scenario.parameters
        assert 500 <= parameters["control_sample_size"] <= 50_000
        assert 500 <= parameters["treatment_sample_size"] <= 50_000
        assert 0.0 <= parameters["missing_rate"] <= 0.65
        assert 0.0 <= parameters["noise_ratio"] <= 0.8
        assert 0 <= parameters["event_delay_minutes"] <= 720
