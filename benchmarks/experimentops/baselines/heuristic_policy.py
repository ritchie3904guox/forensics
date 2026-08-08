from __future__ import annotations

from typing import Any, Mapping

from app.tool_registry import AgentState, CapabilityResolver, default_tool_registry
from benchmarks.experimentops.baselines.random_policy import PolicyDecision, _default_arguments


_EVENT_TOOL = {
    "release": "list_recent_releases",
    "channel": "slice_metrics",
    "telemetry": "check_business_events",
    "inventory": "check_business_events",
    "allocation": "check_sample_ratio",
}


class HeuristicPolicy:
    def select(
        self,
        state: AgentState,
        *,
        public_records: Mapping[str, Any],
    ) -> PolicyDecision:
        available = {item.name for item in CapabilityResolver(default_tool_registry()).resolve(state)}
        for mandatory in ("get_experiment_summary", "check_sample_ratio"):
            if mandatory in available:
                return PolicyDecision(mandatory, {})
        for event in public_records.get("events", []):
            candidate = _EVENT_TOOL.get(str(event.get("kind")))
            if candidate in available:
                arguments = _default_arguments(candidate)
                if candidate == "slice_metrics" and event.get("kind") == "channel":
                    arguments = {"dimension": "channel"}
                if candidate == "list_recent_releases" and event.get("platform"):
                    arguments["platform"] = event["platform"]
                return PolicyDecision(candidate, arguments)
        if available:
            selected = sorted(available)[0]
            return PolicyDecision(selected, _default_arguments(selected))
        raise ValueError("No heuristic tool is currently available")
