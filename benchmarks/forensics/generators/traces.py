from __future__ import annotations

from math import ceil
from random import Random


def generate_trace(*, steps: int, seed: int) -> list[dict[str, object]]:
    if steps < 1:
        raise ValueError("steps must be positive")
    rng = Random(seed)
    critical_target = min(steps, rng.randint(2, min(6, steps)))
    early_limit = max(1, ceil(steps * 0.2))
    critical_positions = {rng.randrange(early_limit)}
    while len(critical_positions) < critical_target:
        critical_positions.add(rng.randrange(steps))
    conflict_target = rng.randint(1, min(3, len(critical_positions)))
    conflicting_positions = set(rng.sample(sorted(critical_positions), conflict_target))
    return [
        {
            "step_id": f"step-{index:04d}",
            "evidence_id": f"ev-{index:04d}",
            "critical": index in critical_positions,
            "conflicting": index in conflicting_positions,
            "trusted": rng.random() >= 0.18,
            "summary": (
                "Critical evidence that must survive compaction"
                if index in critical_positions
                else f"Distractor observation {rng.randint(0, 10_000)}"
            ),
        }
        for index in range(steps)
    ]
