from __future__ import annotations

from datetime import datetime
from typing import Literal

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
    budget_remaining: float
    version: int
    root_cause: str = ""
    confidence: float = 0.0
    summary: str = ""


class DemoResetResponse(BaseModel):
    status: Literal["reset"] = "reset"
    experiments: int

