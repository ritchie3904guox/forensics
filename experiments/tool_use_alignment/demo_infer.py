from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

if __package__ in {None, ""}:
    sys.path.append(str(Path(__file__).resolve().parents[2]))
    sys.path.append(str(Path(__file__).resolve().parents[2] / "backend"))

from experiments.tool_use_alignment.data import build_cases
from experiments.tool_use_alignment.prompts import decision_model
from experiments.tool_use_alignment.training_utils import generate_completion, load_model_for_inference, load_tokenizer


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Inspect one adaptive Planner or Finalizer model response.")
    parser.add_argument("--role", choices=("planner", "finalizer"), default="planner")
    parser.add_argument("--model-name", default="Qwen/Qwen3-0.6B")
    parser.add_argument(
        "--adapter-dir",
        type=Path,
        default=Path("experiments/tool_use_alignment/outputs/qwen3-0.6b-sft-dpo"),
    )
    parser.add_argument("--base-only", action="store_true")
    parser.add_argument("--max-new-tokens", type=int, default=512)
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    case = next(item for item in build_cases() if item.role == args.role)
    adapter_dir = None if args.base_only else args.adapter_dir
    if adapter_dir and not adapter_dir.exists():
        raise FileNotFoundError(
            f"Adapter not found: {adapter_dir}. Pass --base-only or train outside the Step 11 dry run."
        )
    tokenizer = load_tokenizer(args.model_name)
    model = load_model_for_inference(args.model_name, adapter_dir)
    output = generate_completion(model, tokenizer, case.prompt, max_new_tokens=args.max_new_tokens)
    parsed = decision_model(case.role).model_validate_json(output)
    print(json.dumps(parsed.model_dump(mode="json"), ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
