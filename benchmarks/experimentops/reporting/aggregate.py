from __future__ import annotations

from collections import defaultdict
from collections.abc import Iterable

from benchmarks.experimentops.schemas import CaseResult


def group_results_by_track(
    results: Iterable[tuple[str, CaseResult]],
) -> dict[str, list[CaseResult]]:
    grouped: dict[str, list[CaseResult]] = defaultdict(list)
    for track, result in results:
        grouped[track].append(result)
    return dict(grouped)
