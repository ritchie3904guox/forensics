from __future__ import annotations

import argparse
import json
from pathlib import Path

from app.agentic_rl import IQLConfig, collect_offline_dataset, evaluate_policy_suite, train_iql


def main() -> None:
    parser = argparse.ArgumentParser(description="Train the CPU-safe ExperimentOps offline IQL controller")
    parser.add_argument("--episodes", type=int, default=600)
    parser.add_argument("--epochs", type=int, default=300)
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--output-dir", type=Path, default=Path("artifacts/iql"))
    args = parser.parse_args()

    dataset = collect_offline_dataset(split="train", episodes=args.episodes, behavior="mixed", seed=args.seed)
    policy, training = train_iql(dataset, config=IQLConfig(epochs=args.epochs, seed=args.seed))
    args.output_dir.mkdir(parents=True, exist_ok=True)
    policy.save(args.output_dir / "policy.pt")
    reports = evaluate_policy_suite(policy, split="test", episodes=100, seed=args.seed)
    payload = {
        "synthetic_data": True,
        "claim_policy": "Do not claim IQL superiority unless this report supports it.",
        "training": training.__dict__,
        "evaluation": {name: report.to_dict() for name, report in reports.items()},
    }
    (args.output_dir / "evaluation.json").write_text(
        json.dumps(payload, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    print(json.dumps(payload, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
