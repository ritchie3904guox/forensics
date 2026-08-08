from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class AblationConfig:
    name: str
    capability_resolver: bool = True
    safety_gate: bool = True
    evidence_gate: bool = True
    structured_context: bool = True
    runbook_rag: bool = True
    lifecycle_memory: bool = True


ABLATIONS = (
    AblationConfig("without_capability_resolver", capability_resolver=False),
    AblationConfig("without_safety_gate", safety_gate=False),
    AblationConfig("without_evidence_gate", evidence_gate=False),
    AblationConfig("without_structured_context", structured_context=False),
    AblationConfig("without_runbook_rag", runbook_rag=False),
    AblationConfig("without_lifecycle_memory", lifecycle_memory=False),
)
