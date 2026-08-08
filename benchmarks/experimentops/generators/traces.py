from __future__ import annotations

from random import Random


def generate_trace(*, steps: int, seed: int) -> list[dict[str, object]]:
    if steps < 1:
        raise ValueError("steps must be positive")
    rng = Random(seed)
    critical_positions = {max(0, steps // 10), max(0, steps // 2), max(0, steps - 3)}
    return [
        {
            "step_id": f"step-{index:04d}",
            "evidence_id": f"ev-{index:04d}",
            "critical": index in critical_positions,
            "conflicting": index == max(0, steps // 2),
            "trusted": index % 11 != 0,
            "summary": (
                "Critical evidence that must survive compaction"
                if index in critical_positions
                else f"Distractor observation {rng.randint(0, 10_000)}"
            ),
        }
        for index in range(steps)
    ]
