from __future__ import annotations

from dataclasses import asdict, dataclass
from enum import StrEnum
from typing import Any

from app.experiment_data import DimensionSlice, FunnelCounts, OperationalSignal


class ScenarioType(StrEnum):
    NORMAL_FLUCTUATION = "normal_fluctuation"
    SAMPLE_RATIO_MISMATCH = "sample_ratio_mismatch"
    ANDROID_PAYMENT_REGRESSION = "android_payment_regression"
    CHANNEL_MIX_SHIFT = "channel_mix_shift"
    TELEMETRY_LOSS = "telemetry_loss"
    INVENTORY_DEPLETION = "inventory_depletion"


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
        payload.pop("recommended_action")
        return payload
