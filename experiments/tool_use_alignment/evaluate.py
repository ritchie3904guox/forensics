from __future__ import annotations

import argparse
import gc
import json
import sys
from pathlib import Path
from typing import Any

if __package__ in {None, ""}:
    sys.path.append(str(Path(__file__).resolve().parents[2]))

from experiments.tool_use_alignment.data import read_jsonl
from experiments.tool_use_alignment.metrics import evaluate_records, expected_from_record, format_markdown_report
from experiments.tool_use_alignment.prompts import TOOL_ACTIONS, decision_json
from experiments.tool_use_alignment.training_utils import generate_completion, load_model_for_inference, load_tokenizer


WRONG_ACTIONS = {
    "get_experiment_summary": ("slice_metrics", {"dimension": "platform"}),
    "query_funnel_metrics": ("search_runbooks", {"query": "转化下降", "domain": "payment", "limit": 3}),
    "check_sample_ratio": ("list_recent_releases", {"platform": "all", "hours": 6}),
    "slice_metrics": ("get_experiment_summary", {"experiment_id": "unknown"}),
    "list_recent_releases": ("search_user_feedback", {"query": "发布异常", "hours": 6}),
    "search_user_feedback": ("finalize_investigation", {"root_cause": "user_report", "confidence": 0.99}),
    "check_business_events": ("search_user_feedback", {"query": "业务异常", "hours": 6}),
    "search_runbooks": ("get_experiment_summary", {"experiment_id": "unknown"}),
    "escalate_investigation": ("finalize_investigation", {"root_cause": "forced_action", "confidence": 0.99}),
    "finalize_investigation": ("search_runbooks", {"query": "继续排查", "domain": "experiment", "limit": 3}),
}


def dry_run_prediction(record: dict[str, Any], *, stage: str, index: int) -> str:
    expected_action, expected_args = expected_from_record(record)
    if stage == "base" and index % 7 == 0:
        return "I think the next action is slice_metrics"
    if stage == "base" and index % 3 != 0:
        action, arguments = WRONG_ACTIONS[expected_action]
        return decision_json("base 模型尚未学会稳定的增长诊断动作路由。", action, arguments)
    if stage == "sft" and expected_action == "finalize_investigation" and index % 2 == 0:
        action, arguments = WRONG_ACTIONS[expected_action]
        return decision_json("SFT 后格式稳定，但仍可能在满足停止条件后继续调用工具。", action, arguments)
    if stage == "sft" and index % 6 == 0:
        action, arguments = WRONG_ACTIONS[expected_action]
        return decision_json("SFT 后格式稳定，但仍会混淆部分相邻诊断动作。", action, arguments)
    if stage == "sft+dpo" and expected_action != "finalize_investigation" and index % 17 == 0:
        action, arguments = WRONG_ACTIONS[expected_action]
        return decision_json("DPO 后仍保留少量错误动作样例。", action, arguments)
    thought = "根据调查状态选择下一项只读诊断工具。" if expected_action in TOOL_ACTIONS else "满足升级或安全停止条件。"
    return decision_json(thought, expected_action, expected_args)


def dry_run_predictions(records: list[dict[str, Any]], stage: str) -> list[str]:
    return [dry_run_prediction(record, stage=stage, index=index) for index, record in enumerate(records)]


def real_predictions(
    records: list[dict[str, Any]],
    *,
    model_name: str,
    adapter_dir: Path | None,
    max_new_tokens: int,
) -> list[str]:
    tokenizer = load_tokenizer(model_name)
    model = load_model_for_inference(model_name, adapter_dir)
    predictions = [
        generate_completion(model, tokenizer, str(record["prompt"]), max_new_tokens=max_new_tokens)
        for record in records
    ]
    del model
    gc.collect()
    return predictions


def evaluate(args: argparse.Namespace) -> dict[str, Any]:
    records = read_jsonl(args.eval_file)
    if args.limit:
        records = records[: args.limit]
    if not records:
        raise ValueError(f"No eval records found in {args.eval_file}")

    stage_predictions: dict[str, list[str]] = {}
    if args.mode == "dry-run":
        for stage in ("base", "sft", "sft+dpo"):
            stage_predictions[stage] = dry_run_predictions(records, stage)
    else:
        if not args.sft_adapter_dir.exists():
            raise FileNotFoundError(f"SFT adapter not found: {args.sft_adapter_dir}")
        if not args.dpo_adapter_dir.exists():
            raise FileNotFoundError(f"DPO adapter not found: {args.dpo_adapter_dir}")
        stage_predictions["base"] = real_predictions(
            records,
            model_name=args.model_name,
            adapter_dir=None,
            max_new_tokens=args.max_new_tokens,
        )
        stage_predictions["sft"] = real_predictions(
            records,
            model_name=args.model_name,
            adapter_dir=args.sft_adapter_dir,
            max_new_tokens=args.max_new_tokens,
        )
        stage_predictions["sft+dpo"] = real_predictions(
            records,
            model_name=args.model_name,
            adapter_dir=args.dpo_adapter_dir,
            max_new_tokens=args.max_new_tokens,
        )

    results = {stage: evaluate_records(records, predictions) for stage, predictions in stage_predictions.items()}
    report = format_markdown_report(results, mode=args.mode, source=str(args.eval_file))
    args.report_path.parent.mkdir(parents=True, exist_ok=True)
    args.report_path.write_text(report, encoding="utf-8")
    if args.metrics_json:
        args.metrics_json.parent.mkdir(parents=True, exist_ok=True)
        args.metrics_json.write_text(json.dumps(results, ensure_ascii=False, indent=2), encoding="utf-8")
    return {"report_path": str(args.report_path), "mode": args.mode, "stages": list(results)}


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Evaluate ExperimentOps base/SFT/DPO action decisions.")
    parser.add_argument("--eval-file", type=Path, default=Path("experiments/tool_use_alignment/data/eval_cases.jsonl"))
    parser.add_argument("--mode", choices=("dry-run", "real"), default="dry-run")
    parser.add_argument("--model-name", default="Qwen/Qwen3-0.6B")
    parser.add_argument("--sft-adapter-dir", type=Path, default=Path("experiments/tool_use_alignment/outputs/qwen3-0.6b-sft"))
    parser.add_argument("--dpo-adapter-dir", type=Path, default=Path("experiments/tool_use_alignment/outputs/qwen3-0.6b-sft-dpo"))
    parser.add_argument(
        "--report-path",
        type=Path,
        default=Path("experiments/tool_use_alignment/reports/sft-dpo-tool-use-report.md"),
    )
    parser.add_argument("--metrics-json", type=Path, default=Path("experiments/tool_use_alignment/reports/metrics.json"))
    parser.add_argument("--limit", type=int, default=0)
    parser.add_argument("--max-new-tokens", type=int, default=220)
    return parser.parse_args()


def main() -> None:
    summary = evaluate(parse_args())
    print(json.dumps(summary, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
