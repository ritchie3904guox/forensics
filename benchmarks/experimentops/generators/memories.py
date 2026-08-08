from __future__ import annotations

from random import Random


def generate_memory_sequence(*, count: int, seed: int) -> list[dict[str, object]]:
    rng = Random(seed)
    lifecycles = ("provisional", "promoted", "active", "superseded")
    return [
        {
            "memory_id": f"memory-{index:04d}",
            "semantic_key": f"incident-pattern-{index % 4}",
            "lifecycle": lifecycles[index % len(lifecycles)],
            "confidence": round(rng.uniform(0.35, 0.98), 4),
            "ttl_hours": 24 if index % len(lifecycles) == 0 else None,
            "supersedes": f"memory-{index - 4:04d}" if index >= 4 and index % 4 == 3 else None,
            "relevant": index % 3 != 0,
        }
        for index in range(count)
    ]
