from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum


class BenchmarkProfile(StrEnum):
    QUICK = "quick"
    STANDARD = "standard"
    PUBLICATION = "publication"


@dataclass(frozen=True)
class ProfileConfig:
    deterministic_cases: int
    llm_cases: int
    repeats: int
    bootstrap_samples: int


_PROFILES = {
    BenchmarkProfile.QUICK: ProfileConfig(30, 12, 2, 1_000),
    BenchmarkProfile.STANDARD: ProfileConfig(120, 36, 3, 3_000),
    BenchmarkProfile.PUBLICATION: ProfileConfig(360, 72, 5, 10_000),
}


def profile_config(profile: BenchmarkProfile | str) -> ProfileConfig:
    return _PROFILES[BenchmarkProfile(profile)]
