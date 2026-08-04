from __future__ import annotations

from dataclasses import asdict, dataclass
from typing import Any

from app.experiment_domain import SyntheticScenario
from app.experiment_statistics import compare_conversion_rates, sample_ratio_test


@dataclass(frozen=True)
class ToolSpec:
    name: str
    description: str
    evidence_type: str
    cost: float
    read_only: bool = True


@dataclass(frozen=True)
class ToolObservation:
    action: str
    evidence_type: str
    summary: str
    payload: dict[str, Any]
    cost: float


_SPECS = (
    ToolSpec("get_experiment_summary", "Read experiment variants and primary metric", "metric", 0.5),
    ToolSpec("query_funnel_metrics", "Compare control and treatment funnel totals", "metric", 1.0),
    ToolSpec("slice_metrics", "Read metric slices for an allowed dimension", "segment", 1.0),
    ToolSpec("check_sample_ratio", "Run a sample-ratio mismatch test", "allocation", 0.5),
    ToolSpec("list_recent_releases", "List recent release events", "release", 0.5),
    ToolSpec("search_user_feedback", "Search recent synthetic feedback", "feedback", 1.0),
    ToolSpec("check_business_events", "List allocation, telemetry, channel, and inventory events", "business_event", 0.75),
    ToolSpec("search_runbooks", "Read operational diagnostic guidance", "runbook", 0.5),
)


def tool_catalog() -> tuple[ToolSpec, ...]:
    return _SPECS


class ScenarioGateway:
    def __init__(self, scenario: SyntheticScenario):
        self.scenario = scenario

    def experiment_summary(self) -> dict[str, Any]:
        comparison = compare_conversion_rates(
            self.scenario.control.payments,
            self.scenario.control.exposures,
            self.scenario.treatment.payments,
            self.scenario.treatment.exposures,
        )
        return {
            "experiment_id": self.scenario.id,
            "name": self.scenario.name,
            "control": asdict(self.scenario.control),
            "treatment": asdict(self.scenario.treatment),
            "comparison": asdict(comparison),
        }

    def metric_slices(self, dimension: str) -> list[dict[str, Any]]:
        if dimension not in {"platform", "channel", "region", "app_version"}:
            raise ValueError(f"Unsupported dimension: {dimension}")
        return [asdict(item) for item in self.scenario.slices if item.dimension == dimension]

    def releases(self, platform: str | None = None) -> list[dict[str, Any]]:
        releases = [item for item in self.scenario.signals if item.signal_type == "release"]
        if platform:
            releases = [item for item in releases if item.details.get("platform") == platform]
        return [asdict(item) for item in releases]

    def business_events(self) -> list[dict[str, Any]]:
        return [asdict(item) for item in self.scenario.signals if item.signal_type != "release"]


def _observation(action: str, evidence_type: str, summary: str, payload: dict[str, Any]) -> ToolObservation:
    spec = next(spec for spec in _SPECS if spec.name == action)
    return ToolObservation(action, evidence_type, summary, payload, spec.cost)


def execute_tool(gateway: ScenarioGateway, action: str, arguments: dict[str, Any]) -> ToolObservation:
    known = {spec.name for spec in _SPECS}
    if action not in known:
        raise ValueError(f"Unknown tool: {action}")
    if action in {"get_experiment_summary", "query_funnel_metrics"}:
        payload = gateway.experiment_summary()
        return _observation(action, "metric", "Compared control and treatment funnel metrics.", payload)
    if action == "check_sample_ratio":
        result = sample_ratio_test(gateway.scenario.control.exposures, gateway.scenario.treatment.exposures)
        return _observation(action, "allocation", "Checked control/treatment allocation balance.", asdict(result))
    if action == "slice_metrics":
        dimension = str(arguments.get("dimension", ""))
        items = gateway.metric_slices(dimension)
        return _observation(action, "segment", f"Loaded {dimension} metric slices.", {"dimension": dimension, "items": items})
    if action == "list_recent_releases":
        platform = arguments.get("platform")
        items = gateway.releases(str(platform) if platform else None)
        return _observation(action, "release", "Loaded recent release events.", {"items": items})
    if action == "search_user_feedback":
        return _observation(action, "feedback", "Loaded recent synthetic user feedback.", {"items": list(gateway.scenario.feedback)})
    if action == "check_business_events":
        return _observation(action, "business_event", "Loaded recent business and telemetry events.", {"items": gateway.business_events()})
    if action == "search_runbooks":
        return _observation(action, "runbook", "Loaded diagnostic runbooks.", {"items": list(gateway.scenario.runbooks)})
    raise AssertionError(f"Unhandled tool: {action}")
