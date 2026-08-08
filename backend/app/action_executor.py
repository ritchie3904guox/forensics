from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

from app.experiment_data import MetricWindow
from app.experiment_statistics import ConversionComparison, compare_conversion_rates


class RecoverySimulationGateway(Protocol):
    def simulate_action(self, investigation_id: str, action: str) -> tuple[MetricWindow, MetricWindow]: ...

    def metric_window(self, window_id: str) -> MetricWindow: ...


@dataclass(frozen=True)
class ActionExecutionResult:
    action: str
    investigation_id: str
    executed: bool
    online_impact: bool
    gateway: str
    experiment_id: str
    before_window_id: str
    after_window_id: str


@dataclass(frozen=True)
class RecoveryVerificationResult:
    investigation_id: str
    recovered: bool
    source: str
    before: ConversionComparison
    after: ConversionComparison


class SyntheticActionExecutor:
    """Executes only allow-listed actions against a no-impact demo gateway."""

    allowed_actions = frozenset({"rollback_release", "pause_variant"})

    def __init__(self, gateway: RecoverySimulationGateway):
        self.gateway = gateway

    def execute(self, action: str, investigation_id: str) -> ActionExecutionResult:
        if action not in self.allowed_actions:
            raise ValueError(f"Unsupported guarded action: {action}")
        before, after = self.gateway.simulate_action(investigation_id, action)
        return ActionExecutionResult(
            action=action,
            investigation_id=investigation_id,
            executed=True,
            online_impact=False,
            gateway="synthetic_experiment_gateway",
            experiment_id=before.experiment_id,
            before_window_id=before.id,
            after_window_id=after.id,
        )

    def verify_recovery(
        self,
        investigation_id: str,
        execution: ActionExecutionResult,
    ) -> RecoveryVerificationResult:
        if not execution.executed or execution.investigation_id != investigation_id:
            raise ValueError("Recovery verification requires a matching successful execution")
        before_window = self.gateway.metric_window(execution.before_window_id)
        after_window = self.gateway.metric_window(execution.after_window_id)
        before = compare_conversion_rates(
            before_window.control.payments,
            before_window.control.exposures,
            before_window.treatment.payments,
            before_window.treatment.exposures,
        )
        after = compare_conversion_rates(
            after_window.control.payments,
            after_window.control.exposures,
            after_window.treatment.payments,
            after_window.treatment.exposures,
        )
        incident_present = before.significant and before.absolute_change < 0
        returned_to_expected_range = after.absolute_change >= -0.005 and not after.significant
        return RecoveryVerificationResult(
            investigation_id=investigation_id,
            recovered=incident_present and returned_to_expected_range,
            source="synthetic_verification_gateway",
            before=before,
            after=after,
        )
