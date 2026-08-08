from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys

REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from experiments.agentic_rl.offline import (
    IQLConfig,
    collect_offline_dataset,
    train_iql,
    validate_offline_dataset,
)


def main() -> None:
    parser = argparse.ArgumentParser(description="Validate or explicitly train the governed offline IQL protocol")
    parser.add_argument("--episodes", type=int, default=600)
    parser.add_argument("--epochs", type=int, default=300)
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--output-dir", type=Path, default=Path("artifacts/iql"))
    parser.add_argument(
        "--train",
        action="store_true",
        help="Explicitly optimize and save a checkpoint; omitted for the schema-only dry run.",
    )
    args = parser.parse_args()

    dataset = collect_offline_dataset(split="train", episodes=args.episodes, behavior="mixed", seed=args.seed)
    validation = validate_offline_dataset(dataset)
    payload = {
        "synthetic_data": True,
        "mode": "train" if args.train else "schema-dry-run",
        "dataset_metadata": dataset.metadata,
        "episodes": len(dataset.episode_seeds),
        "transitions": len(dataset.transitions),
        "validation": validation,
    }
    if args.train:
        policy, training = train_iql(dataset, config=IQLConfig(epochs=args.epochs, seed=args.seed))
        args.output_dir.mkdir(parents=True, exist_ok=True)
        policy.save(args.output_dir / "policy.pt")
        payload["training"] = training.__dict__
        payload["checkpoint"] = str(args.output_dir / "policy.pt")
    print(json.dumps(payload, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
