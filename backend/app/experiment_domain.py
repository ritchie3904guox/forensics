from __future__ import annotations

from dataclasses import asdict, dataclass, field
from enum import StrEnum
from typing import Any


class ScenarioType(StrEnum):
    NORMAL_FLUCTUATION = "normal_fluctuation"
    SAMPLE_RATIO_MISMATCH = "sample_ratio_mismatch"
    ANDROID_PAYMENT_REGRESSION = "android_payment_regression"
    CHANNEL_MIX_SHIFT = "channel_mix_shift"
    TELEMETRY_LOSS = "telemetry_loss"
    INVENTORY_DEPLETION = "inventory_depletion"


@dataclass(frozen=True)
class FunnelCounts:
    exposures: int
    clicks: int
    add_to_carts: int
    orders: int
    payments: int

    @property
    def payment_rate(self) -> float:
        return self.payments / self.exposures if self.exposures else 0.0


@dataclass(frozen=True)
class DimensionSlice:
    dimension: str
    value: str
    variant: str
    counts: FunnelCounts


@dataclass(frozen=True)
class OperationalSignal:
    signal_type: str
    title: str
    occurred_at: str
    details: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class SyntheticScenario:
    id: str
    name: str
    split: str
    seed: int
    scenario_type: ScenarioType
    control: FunnelCounts
    treatment: FunnelCounts
    slices: tuple[DimensionSlice, ...]
    signals: tuple[OperationalSignal, ...]
    feedback: tuple[str, ...]
    runbooks: tuple[str, ...]
    recommended_action: str
    hidden_root_cause: str

    def public_payload(self) -> dict[str, Any]:
        payload = asdict(self)
        payload.pop("hidden_root_cause")
        payload.pop("scenario_type")
        payload.pop("seed")
        payload.pop("split")
        return payload
