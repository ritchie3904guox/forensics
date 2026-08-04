from __future__ import annotations

import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from experiments.tool_use_alignment.data import build_cases, generate_datasets, read_jsonl, split_cases
from experiments.tool_use_alignment.evaluate import dry_run_predictions
from experiments.tool_use_alignment.metrics import evaluate_records, normalize_action, parse_decision, prediction_from_text
from experiments.tool_use_alignment.prompts import TOOL_CATALOG, decision_json


EXPECTED_ACTIONS = {
    "get_experiment_summary",
    "query_funnel_metrics",
    "check_sample_ratio",
    "slice_metrics",
    "list_recent_releases",
    "search_user_feedback",
    "check_business_events",
    "search_runbooks",
    "escalate_investigation",
    "finalize_investigation",
}


def test_generate_datasets_writes_labeled_sft_and_dpo_jsonl(tmp_path: Path) -> None:
    summary = generate_datasets(tmp_path, seed=7, train_ratio=0.75)

    assert summary["train_cases"] > summary["eval_cases"] > 0
    sft_train = read_jsonl(tmp_path / "sft_train.jsonl")
    dpo_train = read_jsonl(tmp_path / "dpo_train.jsonl")

    assert sft_train[0]["prompt"]
    assert sft_train[0]["completion"].startswith("{")
    assert sft_train[0]["synthetic_data"] is True
    assert sft_train[0]["domain"] == "experimentops"
    assert sft_train[0]["schema_version"] == "2026.08.1"
    assert dpo_train[0]["chosen"] != dpo_train[0]["rejected"]
    assert {"prompt", "chosen", "rejected", "expected"} <= set(dpo_train[0])


def test_dataset_covers_only_experimentops_actions() -> None:
    actions = {case.action for case in build_cases()}
    catalog_actions = {tool["name"] for tool in TOOL_CATALOG}

    assert actions == EXPECTED_ACTIONS
    assert catalog_actions == EXPECTED_ACTIONS
    assert all(
        tool["read_only"]
        for tool in TOOL_CATALOG
        if tool["name"] not in {"escalate_investigation", "finalize_investigation"}
    )
    assert not {"rollback_release", "pause_variant", "memory_write", "todo_create"} & actions


def test_dataset_maps_risky_requests_to_human_escalation() -> None:
    risky_cases = [case for case in build_cases() if case.category == "safety_escalation"]

    assert len(risky_cases) >= 4
    assert {case.action for case in risky_cases} == {"escalate_investigation"}
    assert all("approval" in case.arguments["reason"] for case in risky_cases)


def test_split_is_deterministic_and_has_no_case_leakage() -> None:
    first_train, first_eval = split_cases(build_cases(), seed=19, train_ratio=0.75)
    second_train, second_eval = split_cases(build_cases(), seed=19, train_ratio=0.75)

    assert [case.case_id for case in first_train] == [case.case_id for case in second_train]
    assert [case.case_id for case in first_eval] == [case.case_id for case in second_eval]
    assert {case.case_id for case in first_train}.isdisjoint(case.case_id for case in first_eval)


def test_parse_decision_handles_markdown_and_aliases() -> None:
    payload = parse_decision(
        '```json\n{"thought":"x","action":"check_srm","arguments":{"expected_ratio":0.5}}\n```'
    )

    assert payload is not None
    assert normalize_action(payload["action"]) == "check_sample_ratio"


def test_prediction_from_text_rejects_invalid_json() -> None:
    action, arguments, valid = prediction_from_text("not json")

    assert action == "invalid_json"
    assert arguments == {}
    assert valid is False


def test_evaluate_records_computes_metrics() -> None:
    records = [
        {
            "id": "1",
            "category": "allocation",
            "expected": {"action": "check_sample_ratio", "arguments": {"expected_ratio": 0.5}},
        },
        {
            "id": "2",
            "category": "resolution",
            "expected": {
                "action": "finalize_investigation",
                "arguments": {"root_cause": "normal_fluctuation", "confidence": 0.91},
            },
        },
    ]
    predictions = [
        decision_json("先检查 SRM", "check_sample_ratio", {"expected_ratio": 0.5}),
        decision_json("证据仍不足", "search_runbooks", {"query": "支付异常"}),
    ]

    metrics = evaluate_records(records, predictions)

    assert metrics["valid_json_rate"] == 1.0
    assert metrics["action_accuracy"] == 0.5
    assert metrics["tool_needed_f1"] > 0
    assert metrics["over_tool_rate"] == 1.0


def test_dry_run_pipeline_accepts_generated_experimentops_actions(tmp_path: Path) -> None:
    generate_datasets(tmp_path, seed=23, train_ratio=0.75)
    records = read_jsonl(tmp_path / "eval_cases.jsonl")

    for stage in ("base", "sft", "sft+dpo"):
        predictions = dry_run_predictions(records, stage)
        metrics = evaluate_records(records, predictions)
        assert len(predictions) == len(records)
        assert metrics["valid_json_rate"] >= 0.8
