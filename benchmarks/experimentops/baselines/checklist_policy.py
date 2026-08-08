from __future__ import annotations

from app.tool_registry import AgentState, CapabilityResolver, default_tool_registry
from benchmarks.experimentops.baselines.random_policy import PolicyDecision, _default_arguments


_CHECKLIST = (
    "get_experiment_summary",
    "query_funnel_metrics",
    "check_sample_ratio",
    "slice_metrics",
    "list_recent_releases",
    "search_user_feedback",
    "check_business_events",
    "search_runbooks",
)


class ChecklistPolicy:
    def select(self, state: AgentState) -> PolicyDecision:
        available = {item.name for item in CapabilityResolver(default_tool_registry()).resolve(state)}
        selected = next((name for name in _CHECKLIST if name in available), None)
        if selected is None:
            raise ValueError("No checklist tool is currently available")
        return PolicyDecision(selected, _default_arguments(selected))
