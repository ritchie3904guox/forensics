from __future__ import annotations

from dataclasses import dataclass
from random import Random
from typing import Any

from app.tool_registry import AgentState, CapabilityResolver, default_tool_registry


@dataclass(frozen=True)
class PolicyDecision:
    tool_name: str
    arguments: dict[str, Any]


class RandomValidPolicy:
    def __init__(self, *, seed: int):
        self.seed = seed

    def select(self, state: AgentState) -> PolicyDecision:
        available = CapabilityResolver(default_tool_registry()).resolve(state)
        if not available:
            raise ValueError("No valid tool is available")
        selected = Random(self.seed).choice(available)
        return PolicyDecision(selected.name, _default_arguments(selected.name))


def _default_arguments(tool_name: str) -> dict[str, Any]:
    if tool_name == "slice_metrics":
        return {"dimension": "platform"}
    if tool_name == "list_recent_releases":
        return {"hours": 6, "platform": None}
    if tool_name in {"search_user_feedback", "check_business_events"}:
        return {"hours": 6}
    if tool_name == "search_runbooks":
        return {"query": "experiment anomaly investigation", "domain": None, "limit": 3}
    return {}
