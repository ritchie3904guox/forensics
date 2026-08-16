from __future__ import annotations

import argparse
import gc
import json
import time
from pathlib import Path
from typing import Any

from experiments.tool_use_alignment.cpu_alignment_experiment import (
    _batched,
    _case_from_record,
    _score,
)
from experiments.tool_use_alignment.data import AlignmentCase, read_jsonl, write_jsonl
from experiments.tool_use_alignment.prompts import build_messages
from experiments.tool_use_alignment.training_utils import (
    first_json_object_text,
    load_model_for_inference,
    load_tokenizer,
)


FORMAT_CONTRACT = (
    " Output exactly one compact JSON object and no prose or Markdown. Follow response_schema exactly, "
    "including every required field. For Planner, select only a tool listed in available_tools and make "
    "arguments match that tool's input_schema. For Finalizer, cite only IDs in evidence_index and retain "
    "every material conflict in conflicting_evidence_ids and rejected_hypotheses."
)


def _example_messages(train_file: Path | None, shots_per_role: int) -> dict[str, list[dict[str, str]]]:
    examples: dict[str, list[dict[str, str]]] = {"planner": [], "finalizer": []}
    if not train_file or shots_per_role == 0:
        return examples
    counts = {"planner": 0, "finalizer": 0}
    seen_categories: dict[str, set[str]] = {"planner": set(), "finalizer": set()}
    rows = read_jsonl(train_file)
    for prefer_new_category in (True, False):
        for row in rows:
            role = str(row["role"])
            if counts[role] >= shots_per_role:
                continue
            category = str(row["category"])
            if prefer_new_category and category in seen_categories[role]:
                continue
            messages = row["messages"]
            examples[role].extend(
                [
                    {"role": "user", "content": str(messages[1]["content"])},
                    {"role": "assistant", "content": str(row["completion"])},
                ]
            )
            seen_categories[role].add(category)
            counts[role] += 1
        if all(count >= shots_per_role for count in counts.values()):
            break
    if any(count < shots_per_role for count in counts.values()):
        raise ValueError(f"not enough role examples for shots_per_role={shots_per_role}: {counts}")
    return examples


def _prompt(
    tokenizer: Any,
    case: AlignmentCase,
    examples: dict[str, list[dict[str, str]]],
) -> str:
    target = build_messages(case.role, case.context_snapshot)
    messages = [
        {"role": "system", "content": target[0]["content"] + FORMAT_CONTRACT},
        *examples[case.role],
        target[1],
    ]
    return tokenizer.apply_chat_template(
        messages,
        tokenize=False,
        add_generation_prompt=True,
        enable_thinking=False,
    )


def evaluate(args: argparse.Namespace) -> dict[str, Any]:
    import torch

    cases = [_case_from_record(row) for row in read_jsonl(args.test_file)]
    if args.limit:
        cases = cases[: args.limit]
    tokenizer = load_tokenizer(args.model_name)
    tokenizer.padding_side = "left"
    examples = _example_messages(args.train_file, args.shots_per_role)
    model = load_model_for_inference(args.model_name)
    model.config.use_cache = True
    predictions: dict[str, str] = {}
    if args.resume_predictions:
        predictions = {
            str(row["case_id"]): str(row["raw"])
            for row in read_jsonl(args.resume_predictions)
        }
    pending_cases = [case for case in cases if case.case_id not in predictions]
    started = time.perf_counter()
    for batch in _batched(pending_cases, args.batch_size):
        prompts = [_prompt(tokenizer, case, examples) for case in batch]
        encoded = tokenizer(prompts, return_tensors="pt", padding=True)
        prompt_width = encoded["input_ids"].shape[1]
        encoded = encoded.to(next(model.parameters()).device)
        with torch.no_grad():
            generated = model.generate(
                **encoded,
                max_new_tokens=args.max_new_tokens,
                do_sample=False,
                use_cache=True,
                pad_token_id=tokenizer.pad_token_id,
                eos_token_id=tokenizer.eos_token_id,
            )
        for case, row in zip(batch, generated, strict=True):
            decoded = tokenizer.decode(row[prompt_width:], skip_special_tokens=True).strip()
            predictions[case.case_id] = first_json_object_text(decoded) or decoded
    elapsed = time.perf_counter() - started
    scored = _score(cases, predictions)
    result = {
        "baseline": "qwen3_0.6b_prompt_only",
        "model": args.model_name,
        "chat_template": True,
        "thinking": False,
        "format_contract": FORMAT_CONTRACT.strip(),
        "shots_per_role": args.shots_per_role,
        "test_cases": len(cases),
        "generated_cases": len(pending_cases),
        "reused_cases": len(cases) - len(pending_cases),
        "batch_size": args.batch_size,
        "max_new_tokens": args.max_new_tokens,
        "elapsed_seconds": round(elapsed, 2),
        "metrics": scored["metrics"],
    }
    args.output_dir.mkdir(parents=True, exist_ok=True)
    suffix = f"{args.shots_per_role}shot"
    write_jsonl(args.output_dir / f"prompt_{suffix}_predictions.jsonl", scored["predictions"])
    (args.output_dir / f"prompt_{suffix}_results.json").write_text(
        json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    del model
    gc.collect()
    return result


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Evaluate a stronger prompt-only Qwen3 CPU baseline")
    parser.add_argument("--model-name", default="models/Qwen3-0.6B")
    parser.add_argument("--test-file", type=Path, required=True)
    parser.add_argument("--train-file", type=Path)
    parser.add_argument("--output-dir", type=Path, required=True)
    parser.add_argument("--shots-per-role", type=int, default=0)
    parser.add_argument("--batch-size", type=int, default=6)
    parser.add_argument("--max-new-tokens", type=int, default=256)
    parser.add_argument("--limit", type=int)
    parser.add_argument("--resume-predictions", type=Path)
    return parser.parse_args()


if __name__ == "__main__":
    print(json.dumps(evaluate(parse_args()), ensure_ascii=False, indent=2))
