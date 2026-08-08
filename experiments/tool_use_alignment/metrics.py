"""Schema parsing helpers retained for offline inspection.

Step 11 intentionally does not compute model-quality metrics. A later benchmark
must define its task set, baselines, and metrics before adding evaluation here.
"""

from __future__ import annotations

import json
from typing import Any

from pydantic import ValidationError

from experiments.tool_use_alignment.prompts import DecisionRole, decision_model


def parse_decision(text: str) -> dict[str, Any] | None:
    stripped = text.strip()
    if stripped.startswith("```"):
        stripped = stripped.strip("`")
        if stripped.startswith("json"):
            stripped = stripped[4:].strip()
    try:
        payload = json.loads(stripped)
    except json.JSONDecodeError:
        return None
    return payload if isinstance(payload, dict) else None


def validate_prediction(text: str, role: DecisionRole) -> bool:
    try:
        decision_model(role).model_validate_json(text)
    except ValidationError:
        return False
    return True
