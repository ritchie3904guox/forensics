from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

if __package__ in {None, ""}:
    sys.path.append(str(Path(__file__).resolve().parents[2]))
    sys.path.append(str(Path(__file__).resolve().parents[2] / "backend"))

from experiments.tool_use_alignment.data import validate_generated_datasets


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Validate adaptive ExperimentOps alignment data without loading or training a model."
    )
    parser.add_argument(
        "--data-dir",
        type=Path,
        default=Path("experiments/tool_use_alignment/data"),
    )
    return parser.parse_args()


def main() -> None:
    result = validate_generated_datasets(parse_args().data_dir)
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
