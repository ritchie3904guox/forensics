from __future__ import annotations

from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, Field


Role = Literal["operator", "analyst", "approver"]


class LoginRequest(BaseModel):
    email: str = Field(min_length=3, max_length=160)
    password: str = Field(min_length=6, max_length=128)


class TokenResponse(BaseModel):
    access_token: str
    token_type: str = "bearer"


class UserResponse(BaseModel):
    id: str
    email: str
    display_name: str
    role: Role


class ExperimentResponse(BaseModel):
    id: str
    name: str
    status: str
    primary_metric: str
    scenario_label: Literal["synthetic"] = "synthetic"
    control_rate: float
    treatment_rate: float
    relative_change: float


class AlertResponse(BaseModel):
    id: str
    experiment_id: str
    title: str
    severity: str
    status: str
    detected_at: datetime


class InvestigationResponse(BaseModel):
    id: str
    alert_id: str
    status: str
    policy: str
    policy_used: str = "heuristic"
    degraded: bool = False
    degradation_reason: str = ""
    budget_remaining: float
    version: int
    root_cause: str = ""
    confidence: float = 0.0
    summary: str = ""
    proposed_action: str = ""
    action_executed: bool = False
    recovery_verified: bool = False
    recalled_memory_ids: list[str] = Field(default_factory=list)
    steps: list["InvestigationStepResponse"] = Field(default_factory=list)
    evidence: list["EvidenceResponse"] = Field(default_factory=list)
    approval: "ApprovalResponse | None" = None


class InvestigationStepResponse(BaseModel):
    sequence: int
    phase: str
    action: str
    arguments: dict[str, Any]
    observation: str
    evidence_id: str
    cost: float
    budget_remaining: float
    batch_id: str


class EvidenceResponse(BaseModel):
    id: str
    evidence_type: str
    summary: str
    payload: dict[str, Any]


class ApprovalResponse(BaseModel):
    id: str
    action: str
    status: Literal["pending", "approved", "rejected", "executed"]
    comment: str = ""


class ApprovalDecisionRequest(BaseModel):
    decision: Literal["approved", "rejected"]
    comment: str = Field(default="", max_length=1000)
    expected_version: int = Field(ge=1)


class InvestigationFeedbackRequest(BaseModel):
    confirmed_root_cause: Literal[
        "normal_fluctuation",
        "sample_ratio_mismatch",
        "android_payment_regression",
        "channel_mix_shift",
        "telemetry_loss",
        "inventory_depletion",
    ]
    rating: int = Field(ge=1, le=5)
    comment: str = Field(default="", max_length=2000)


class InvestigationFeedbackResponse(BaseModel):
    id: str
    investigation_id: str
    confirmed_root_cause: str
    rating: int
    comment: str
    created_at: datetime


class DemoResetResponse(BaseModel):
    status: Literal["reset"] = "reset"
    experiments: int


class EvaluationResponse(BaseModel):
    id: str
    policy_version: str
    split: str
    episodes: int
    synthetic_data: bool
    training: dict[str, Any]
    metrics: dict[str, dict[str, Any]]
    superiority_claim: str
    artifact_uri: str
    created_at: datetime
