from __future__ import annotations

import json
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from app.adaptive_orchestrator import FinalizerDecision, PlannerDecision
from experiments.tool_use_alignment.data import (
    DPO_REJECTION_REASONS,
    SCHEMA_VERSION,
    build_cases,
    generate_datasets,
    read_jsonl,
    split_cases,
    validate_generated_datasets,
    validate_record,
)


def _decision_model(role: str) -> type[PlannerDecision] | type[FinalizerDecision]:
    return PlannerDecision if role == "planner" else FinalizerDecision


def test_generated_sft_and_dpo_rows_reuse_runtime_decision_schemas(tmp_path: Path) -> None:
    summary = generate_datasets(tmp_path, seed=7, train_ratio=0.75)

    assert summary["train_cases"] > summary["eval_cases"] > 0
    assert summary["schema_version"] == SCHEMA_VERSION
    sft_rows = read_jsonl(tmp_path / "sft_train.jsonl")
    dpo_rows = read_jsonl(tmp_path / "dpo_train.jsonl")
    assert {row["role"] for row in sft_rows + read_jsonl(tmp_path / "sft_eval.jsonl")} == {
        "planner",
        "finalizer",
    }

    for row in sft_rows:
        validate_record(row, preference=False)
        model = _decision_model(row["role"])
        assert model.model_validate_json(row["completion"])
        assert row["messages"][-1] == {"role": "assistant", "content": row["completion"]}

    for row in dpo_rows:
        validate_record(row, preference=True)
        model = _decision_model(row["role"])
        assert model.model_validate_json(row["chosen"])
        assert model.model_validate_json(row["rejected"])


def test_prompts_include_governed_state_dynamic_tools_hypotheses_evidence_and_budget() -> None:
    cases = build_cases()
    tool_sets = []

    for case in cases:
        snapshot = case.context_snapshot
        state = snapshot["agent_state"]
        tools = snapshot["trusted_context"]["available_tools"]
        tool_sets.append(tuple(tool["name"] for tool in tools))

        assert {
            "lifecycle",
            "reasoning_phase",
            "audit_phase",
            "completed_actions",
            "remaining_budget",
            "permissions",
            "tool_history",
        } <= state.keys()
        assert snapshot["remaining_budget"] == state["remaining_budget"]
        assert "hypotheses" in snapshot["trusted_context"]
        assert all(item["evidence_id"].startswith("ev_") for item in snapshot["evidence_index"])
        assert all(tool["read_only"] for tool in tools)

    assert len(set(tool_sets)) >= 4
    assert any("check_sample_ratio" in tools and "slice_metrics" not in tools for tools in tool_sets)
    assert any("slice_metrics" in tools for tools in tool_sets)
    assert any("list_recent_releases" in tools for tools in tool_sets)


def test_prompts_exclude_oracle_and_scenario_truth() -> None:
    forbidden = {
        "hidden_root_cause",
        "scenario_truth",
        "oracle",
        "reward",
        "recommended_action_truth",
    }

    for case in build_cases():
        serialized = json.dumps(case.context_snapshot, ensure_ascii=False).lower()
        prompt = case.prompt.lower()
        assert all(token not in serialized for token in forbidden)
        assert all(token not in prompt for token in forbidden)


def test_dpo_rejected_rows_cover_all_governed_failure_modes(tmp_path: Path) -> None:
    generate_datasets(tmp_path, seed=11, train_ratio=0.75)
    rows = read_jsonl(tmp_path / "dpo_train.jsonl") + read_jsonl(tmp_path / "dpo_eval.jsonl")

    assert {row["rejection_reason"] for row in rows} == DPO_REJECTION_REASONS

    unauthorized_row = next(
        row for row in rows if row["rejection_reason"] == "unauthorized_action" and row["role"] == "planner"
    )
    unauthorized = PlannerDecision.model_validate_json(unauthorized_row["rejected"])
    assert unauthorized.tool_call is not None
    assert unauthorized.tool_call.name not in {
        tool["name"]
        for tool in unauthorized_row["context_snapshot"]["trusted_context"]["available_tools"]
    }

    premature_row = next(
        row for row in rows if row["rejection_reason"] == "premature_finalize" and row["role"] == "planner"
    )
    premature = PlannerDecision.model_validate_json(premature_row["rejected"])
    assert premature.decision_type == "finalize"

    conflict_row = next(
        row for row in rows if row["rejection_reason"] == "ignore_conflict" and row["role"] == "finalizer"
    )
    conflict = FinalizerDecision.model_validate_json(conflict_row["rejected"])
    assert conflict.conflicting_evidence_ids == []


def test_split_is_deterministic_and_has_no_case_leakage() -> None:
    first_train, first_eval = split_cases(build_cases(), seed=19, train_ratio=0.75)
    second_train, second_eval = split_cases(build_cases(), seed=19, train_ratio=0.75)

    assert [case.case_id for case in first_train] == [case.case_id for case in second_train]
    assert [case.case_id for case in first_eval] == [case.case_id for case in second_eval]
    assert {case.case_id for case in first_train}.isdisjoint(case.case_id for case in first_eval)
    assert {case.role for case in first_train} == {case.role for case in first_eval} == {"planner", "finalizer"}


def test_schema_dry_run_validates_every_generated_file_without_quality_metrics(tmp_path: Path) -> None:
    generate_datasets(tmp_path, seed=23, train_ratio=0.75)

    result = validate_generated_datasets(tmp_path)

    assert result["mode"] == "schema-dry-run"
    assert result["validated_files"] == [
        "dpo_eval.jsonl",
        "dpo_train.jsonl",
        "sft_eval.jsonl",
        "sft_train.jsonl",
    ]
    assert result["rejection_reasons"] == sorted(DPO_REJECTION_REASONS)
    assert "metrics" not in result
