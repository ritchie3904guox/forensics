from __future__ import annotations

from random import Random


def generate_fault_plans(*, count: int, seed: int) -> list[dict[str, object]]:
    rng = Random(seed)
    kinds = ("timeout", "http_429", "http_500", "malformed_json", "truncated_json", "tool_unavailable")
    return [
        {
            "fault_id": f"fault-{index:04d}",
            "kind": kinds[index % len(kinds)],
            "attempt": 1 + index % 2,
            "latency_ms": rng.randint(1, 250),
            "recoverable": index % 4 != 2,
        }
        for index in range(count)
    ]
