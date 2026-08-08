from __future__ import annotations

import argparse
import json
from pathlib import Path

from app.experiment_config import settings
from app.runbook_index import BgeM3DenseEncoder, RunbookIndexBuilder, load_runbooks, qdrant_client


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Build and atomically publish the offline Runbook index")
    parser.add_argument("--source", type=Path, default=None, help="Runbook source root containing v1/catalog.yaml")
    parser.add_argument("--qdrant-url", default=settings.qdrant_url)
    parser.add_argument("--alias", default=settings.runbook_alias)
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    encoder = BgeM3DenseEncoder(
        model_name=settings.runbook_dense_model,
        dimension=settings.runbook_dense_dimension,
    )
    result = RunbookIndexBuilder(
        client=qdrant_client(args.qdrant_url, timeout=30.0),
        alias=args.alias,
        dense_encoder=encoder,
    ).build(load_runbooks(args.source))
    print(json.dumps(result.__dict__, ensure_ascii=False, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
