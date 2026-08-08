from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Protocol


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


class ExperimentData(Protocol):
    id: str
    name: str
    control: FunnelCounts
    treatment: FunnelCounts
    slices: tuple[DimensionSlice, ...]
    signals: tuple[OperationalSignal, ...]
    feedback: tuple[str, ...]
    runbooks: tuple[str, ...]


@dataclass(frozen=True)
class MaterializedExperimentData:
    """Public business data available to the runtime investigation path."""

    id: str
    name: str
    control: FunnelCounts
    treatment: FunnelCounts
    slices: tuple[DimensionSlice, ...]
    signals: tuple[OperationalSignal, ...]
    feedback: tuple[str, ...]
    runbooks: tuple[str, ...]

    @classmethod
    def from_payload(cls, experiment_id: str, name: str, payload: dict[str, Any]) -> MaterializedExperimentData:
        return cls(
            id=experiment_id,
            name=name,
            control=FunnelCounts(**payload["control"]),
            treatment=FunnelCounts(**payload["treatment"]),
            slices=tuple(
                DimensionSlice(
                    dimension=item["dimension"],
                    value=item["value"],
                    variant=item["variant"],
                    counts=FunnelCounts(**item["counts"]),
                )
                for item in payload.get("slices", ())
            ),
            signals=tuple(
                OperationalSignal(
                    signal_type=item["signal_type"],
                    title=item["title"],
                    occurred_at=item["occurred_at"],
                    details=dict(item.get("details", {})),
                )
                for item in payload.get("signals", ())
            ),
            feedback=tuple(payload.get("feedback", ())),
            runbooks=tuple(payload.get("runbooks", ())),
        )


@dataclass(frozen=True)
class MetricWindow:
    id: str
    experiment_id: str
    sequence: int
    kind: str
    action: str
    control: FunnelCounts
    treatment: FunnelCounts
