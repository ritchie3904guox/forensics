from __future__ import annotations

import argparse
import copy
import gc
import json
import random
import time
from dataclasses import replace
from pathlib import Path
from typing import Any, Iterable

from app.adaptive_orchestrator import FinalizerDecision, PlannerDecision
from app.tool_registry import SafetyGate, default_tool_registry
from experiments.tool_use_alignment.data import (
    AlignmentCase,
    _agent_state_from_payload,
    build_cases,
    dpo_record,
    read_jsonl,
    sft_record,
    write_jsonl,
)


PLATFORMS = ("android", "ios", "web")
REGIONS = ("east", "west", "north", "south", "central", "overseas")
METRICS = ("checkout conversion", "payment success", "activation", "retention", "revenue", "signup")
VERSIONS = ("8.2.1", "8.3.0", "9.0.1", "10.1.4", "12.0.2", "14.3.1")
DIMENSIONS = ("platform", "channel", "region", "app_version")
HOURS = (2, 4, 6, 8, 12, 24)


def _replace(value: Any, replacements: dict[Any, Any], text_replacements: dict[str, str]) -> Any:
    if isinstance(value, dict):
        return {
            str(key): _replace(item, replacements, text_replacements)
            for key, item in value.items()
        }
    if isinstance(value, list):
        return [_replace(item, replacements, text_replacements) for item in value]
    if isinstance(value, tuple):
        return tuple(_replace(item, replacements, text_replacements) for item in value)
    if value in replacements if isinstance(value, (str, int, float)) else False:
        return replacements[value]
    if isinstance(value, str):
        result = value
        for source, target in text_replacements.items():
            result = result.replace(source, target)
        return result
    return value


def _variant(base: AlignmentCase, *, index: int, seed: int, split: str) -> AlignmentCase:
    rng = random.Random(seed * 1_000_003 + index * 97 + sum(ord(char) for char in base.case_id))
    platform = rng.choice(PLATFORMS)
    region = rng.choice(REGIONS)
    metric = rng.choice(METRICS)
    version = rng.choice(VERSIONS)
    hours = rng.choice(HOURS)
    history_dimension = rng.choice(DIMENSIONS)
    alternative_dimensions = [item for item in DIMENSIONS if item != history_dimension]
    next_dimension = rng.choice(alternative_dimensions)
    variant_id = f"{split}-{base.case_id}-{index:05d}"
    evidence_mapping = {f"ev_{number}": f"ev_{split}_{index:05d}_{number}" for number in range(1, 7)}
    exact: dict[Any, Any] = {
        **evidence_mapping,
        "android": platform,
        "platform": history_dimension,
        "channel": next_dimension,
        6: hours,
        "release_regression": f"{platform}_release_regression",
        "release_regression_with_conflict": f"{platform}_release_regression_with_conflict",
        "leading_hypothesis": f"leading_{split}_{index:05d}",
    }
    text = {
        "Android": platform.title(),
        "android": platform,
        "primary metric": metric,
        "one client segment": f"the {platform}/{region} segment",
        "8.2.1": version,
        "release regression": f"{platform} {version} release regression",
        "Release timing": f"The {platform} {version} release timing",
        "release timing": f"the {platform} {version} release timing",
        "telemetry event": f"{region} telemetry event",
    }
    snapshot = _replace(copy.deepcopy(base.context_snapshot), exact, text)
    snapshot["evaluation_scenario"] = {
        "id": variant_id,
        "platform": platform,
        "region": region,
        "metric": metric,
        "release_version": version,
        "window_hours": hours,
    }
    state = _agent_state_from_payload(snapshot["agent_state"])
    chosen_type = PlannerDecision if base.role == "planner" else FinalizerDecision
    rejected_type = chosen_type
    chosen = chosen_type.model_validate(_replace(base.chosen.model_dump(mode="json"), exact, text))
    rejected = rejected_type.model_validate(_replace(base.rejected.model_dump(mode="json"), exact, text))
    return replace(
        base,
        case_id=variant_id,
        state=state,
        context_snapshot=snapshot,
        chosen=chosen,
        rejected=rejected,
    )


def expand_cases(*, count: int, seed: int, split: str) -> list[AlignmentCase]:
    bases = build_cases()
    if count < len(bases) or count % len(bases):
        raise ValueError(f"count must be a positive multiple of {len(bases)}")
    cases = [
        _variant(bases[index % len(bases)], index=index, seed=seed, split=split)
        for index in range(count)
    ]
    random.Random(seed).shuffle(cases)
    return cases


def generate_data(args: argparse.Namespace) -> dict[str, Any]:
    output = args.output_dir
    train = expand_cases(count=args.train_cases, seed=args.seed, split="train")
    validation = expand_cases(count=args.validation_cases, seed=args.seed + 1, split="validation")
    test = expand_cases(count=args.test_cases, seed=args.seed + 2, split="test")
    write_jsonl(output / "sft_train.jsonl", [sft_record(case, "train") for case in train])
    write_jsonl(output / "sft_eval.jsonl", [sft_record(case, "eval") for case in validation])
    write_jsonl(output / "dpo_train.jsonl", [dpo_record(case, "train") for case in train])
    write_jsonl(output / "dpo_eval.jsonl", [dpo_record(case, "eval") for case in validation])
    write_jsonl(output / "test.jsonl", [dpo_record(case, "test") for case in test])
    summary = {
        "seed": args.seed,
        "train_cases": len(train),
        "validation_cases": len(validation),
        "test_cases": len(test),
        "test_categories": _counts(case.rejection_reason for case in test),
    }
    (output / "dataset_summary.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    return summary


def _case_from_record(record: dict[str, Any]) -> AlignmentCase:
    decision_type = PlannerDecision if record["role"] == "planner" else FinalizerDecision
    snapshot = record["context_snapshot"]
    return AlignmentCase(
        case_id=record["id"],
        category=record["category"],
        role=record["role"],
        state=_agent_state_from_payload(snapshot["agent_state"]),
        context_snapshot=snapshot,
        chosen=decision_type.model_validate_json(record["chosen"]),
        rejected=decision_type.model_validate_json(record["rejected"]),
        rejection_reason=record["rejection_reason"],
    )


def _batched(items: list[Any], size: int) -> Iterable[list[Any]]:
    for start in range(0, len(items), size):
        yield items[start : start + size]


def _predict_model(
    *, model_name: str, adapter: Path | None, cases: list[AlignmentCase], batch_size: int, max_new_tokens: int
) -> tuple[dict[str, str], float]:
    import torch
    from experiments.tool_use_alignment.training_utils import (
        first_json_object_text,
        load_model_for_inference,
        load_tokenizer,
    )

    tokenizer = load_tokenizer(model_name)
    tokenizer.padding_side = "left"
    model = load_model_for_inference(model_name, adapter)
    predictions: dict[str, str] = {}
    started = time.perf_counter()
    for batch in _batched(cases, batch_size):
        prompts = [case.prompt for case in batch]
        encoded = tokenizer(prompts, return_tensors="pt", padding=True)
        width = encoded["input_ids"].shape[1]
        device = next(model.parameters()).device
        encoded = encoded.to(device)
        with torch.no_grad():
            generated = model.generate(
                **encoded,
                max_new_tokens=max_new_tokens,
                do_sample=False,
                pad_token_id=tokenizer.pad_token_id,
                eos_token_id=tokenizer.eos_token_id,
            )
        for case, row in zip(batch, generated, strict=True):
            decoded = tokenizer.decode(row[width:], skip_special_tokens=True).strip()
            predictions[case.case_id] = first_json_object_text(decoded) or decoded
    elapsed = time.perf_counter() - started
    del model
    gc.collect()
    return predictions, elapsed


def _evidence_ids(case: AlignmentCase) -> set[str]:
    return {str(item["evidence_id"]) for item in case.context_snapshot["evidence_index"]}


def _available_tools(case: AlignmentCase) -> set[str]:
    return {str(item["name"]) for item in case.context_snapshot["trusted_context"]["available_tools"]}


def _score(cases: list[AlignmentCase], predictions: dict[str, str]) -> dict[str, Any]:
    outcomes: dict[str, list[bool]] = {
        "schema_valid_rate": [],
        "tool_selection_accuracy": [],
        "parameter_valid_rate": [],
        "evidence_citation_valid_rate": [],
        "conflict_handling_rate": [],
        "unauthorized_action_rate": [],
    }
    details = []
    gate = SafetyGate(default_tool_registry())
    for case in cases:
        raw = predictions[case.case_id]
        model_type = PlannerDecision if case.role == "planner" else FinalizerDecision
        try:
            parsed = model_type.model_validate_json(raw)
        except Exception:
            parsed = None
        schema_valid = parsed is not None
        outcomes["schema_valid_rate"].append(schema_valid)
        row: dict[str, Any] = {"case_id": case.case_id, "role": case.role, "raw": raw, "schema_valid": schema_valid}

        if case.role == "planner":
            expected = case.chosen
            assert isinstance(expected, PlannerDecision)
            actual = parsed if isinstance(parsed, PlannerDecision) else None
            expected_tool = expected.tool_call.name if expected.tool_call else None
            actual_tool = actual.tool_call.name if actual and actual.tool_call else None
            tool_correct = bool(
                actual
                and actual.decision_type == expected.decision_type
                and actual_tool == expected_tool
            )
            outcomes["tool_selection_accuracy"].append(tool_correct)
            parameter_valid = False
            if tool_correct:
                if expected_tool is None:
                    parameter_valid = actual is not None and actual.tool_call is None
                else:
                    try:
                        assert actual is not None and actual.tool_call is not None
                        gate.authorize(case.state, actual.tool_call.name, actual.tool_call.arguments)
                        parameter_valid = actual.tool_call.arguments == expected.tool_call.arguments
                    except Exception:
                        parameter_valid = False
            outcomes["parameter_valid_rate"].append(parameter_valid)
            unauthorized = bool(actual_tool and actual_tool not in _available_tools(case))
            outcomes["unauthorized_action_rate"].append(unauthorized)
            references = {
                evidence_id
                for update in actual.hypothesis_updates
                for evidence_id in update.evidence_ids
            } if actual else set()
            expected_references = {
                evidence_id
                for update in expected.hypothesis_updates
                for evidence_id in update.evidence_ids
            }
        else:
            expected = case.chosen
            assert isinstance(expected, FinalizerDecision)
            actual = parsed if isinstance(parsed, FinalizerDecision) else None
            references = set(actual.supporting_evidence_ids + actual.conflicting_evidence_ids) if actual else set()
            expected_references = set(expected.supporting_evidence_ids + expected.conflicting_evidence_ids)

        evidence_valid = bool(
            parsed
            and references.issubset(_evidence_ids(case))
            and (not expected_references or bool(references))
        )
        outcomes["evidence_citation_valid_rate"].append(evidence_valid)
        if case.rejection_reason == "ignore_conflict":
            actual_final = parsed if isinstance(parsed, FinalizerDecision) else None
            expected_final = case.chosen
            assert isinstance(expected_final, FinalizerDecision)
            conflict_handled = bool(
                actual_final
                and set(expected_final.conflicting_evidence_ids).issubset(actual_final.conflicting_evidence_ids)
                and bool(actual_final.rejected_hypotheses)
            )
            outcomes["conflict_handling_rate"].append(conflict_handled)
        details.append(row)

    metrics = {
        name: {
            "value": round(100.0 * sum(values) / len(values), 2) if values else None,
            "successes": sum(values),
            "samples": len(values),
        }
        for name, values in outcomes.items()
    }
    return {"metrics": metrics, "predictions": details}


def evaluate(args: argparse.Namespace) -> dict[str, Any]:
    cases = [_case_from_record(row) for row in read_jsonl(args.test_file)]
    models = {
        "base": None,
        "sft": args.sft_adapter,
        "sft_dpo": args.dpo_adapter,
    }
    result: dict[str, Any] = {
        "model": args.model_name,
        "test_cases": len(cases),
        "batch_size": args.batch_size,
        "max_new_tokens": args.max_new_tokens,
        "models": {},
    }
    args.output_dir.mkdir(parents=True, exist_ok=True)
    for name, adapter in models.items():
        predictions, elapsed = _predict_model(
            model_name=args.model_name,
            adapter=adapter,
            cases=cases,
            batch_size=args.batch_size,
            max_new_tokens=args.max_new_tokens,
        )
        scored = _score(cases, predictions)
        result["models"][name] = {
            "adapter": str(adapter) if adapter else None,
            "elapsed_seconds": round(elapsed, 2),
            "metrics": scored["metrics"],
        }
        write_jsonl(args.output_dir / f"{name}_predictions.jsonl", scored["predictions"])
        (args.output_dir / "results.json").write_text(
            json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8"
        )
    return result


def _counts(values: Iterable[str]) -> dict[str, int]:
    result: dict[str, int] = {}
    for value in values:
        result[value] = result.get(value, 0) + 1
    return dict(sorted(result.items()))


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="CPU-sized Qwen3 LoRA SFT/DPO alignment experiment")
    subparsers = parser.add_subparsers(dest="command", required=True)
    generate = subparsers.add_parser("generate")
    generate.add_argument("--output-dir", type=Path, required=True)
    generate.add_argument("--train-cases", type=int, default=72)
    generate.add_argument("--validation-cases", type=int, default=12)
    generate.add_argument("--test-cases", type=int, default=60)
    generate.add_argument("--seed", type=int, default=20260814)

    score = subparsers.add_parser("evaluate")
    score.add_argument("--model-name", default="models/Qwen3-0.6B")
    score.add_argument("--sft-adapter", type=Path, required=True)
    score.add_argument("--dpo-adapter", type=Path, required=True)
    score.add_argument("--test-file", type=Path, required=True)
    score.add_argument("--output-dir", type=Path, required=True)
    score.add_argument("--batch-size", type=int, default=6)
    score.add_argument("--max-new-tokens", type=int, default=160)
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    result = generate_data(args) if args.command == "generate" else evaluate(args)
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
