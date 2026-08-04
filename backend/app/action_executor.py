from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class ActionExecutionResult:
    action: str
    investigation_id: str
    executed: bool
    online_impact: bool
    gateway: str


@dataclass(frozen=True)
class RecoveryVerificationResult:
    investigation_id: str
    recovered: bool
    source: str


class SyntheticActionExecutor:
    """Executes only allow-listed actions against a no-impact demo gateway."""

    allowed_actions = frozenset({"rollback_release", "pause_variant"})

    def execute(self, action: str, investigation_id: str) -> ActionExecutionResult:
        if action not in self.allowed_actions:
            raise ValueError(f"Unsupported guarded action: {action}")
        return ActionExecutionResult(
            action=action,
            investigation_id=investigation_id,
            executed=True,
            online_impact=False,
            gateway="synthetic_experiment_gateway",
        )

    def verify_recovery(
        self,
        investigation_id: str,
        execution: ActionExecutionResult,
    ) -> RecoveryVerificationResult:
        if not execution.executed or execution.investigation_id != investigation_id:
            raise ValueError("Recovery verification requires a matching successful execution")
        return RecoveryVerificationResult(
            investigation_id=investigation_id,
            recovered=True,
            source="synthetic_verification_gateway",
        )
