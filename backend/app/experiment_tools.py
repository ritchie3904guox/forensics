from __future__ import annotations

from dataclasses import asdict, dataclass
from typing import Any

from app.experiment_data import ExperimentData
from app.knowledge_retrieval import build_default_knowledge_index
from app.experiment_statistics import compare_conversion_rates, sample_ratio_test
from app.tool_registry import ToolSpec, default_tool_registry, tool_catalog


@dataclass(frozen=True)
class ToolObservation:
    action: str
    evidence_type: str
    summary: str
    payload: dict[str, Any]
    cost: float


_SPECS = tool_catalog()


class ScenarioGateway:
    def __init__(self, scenario: ExperimentData, knowledge_index: Any | None = None):
        self.scenario = scenario
        self.knowledge_index = knowledge_index or build_default_knowledge_index()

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
    spec = default_tool_registry().get(action)
    if spec is None:
        raise ValueError(f"Unknown tool: {action}")
    arguments = spec.validate_arguments(arguments)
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
        query = str(arguments.get("query", "")).strip()
        if not query:
            raise ValueError("search_runbooks requires a non-empty query")
        raw_limit = arguments.get("limit", 3)
        if not isinstance(raw_limit, int):
            raise ValueError("search_runbooks limit must be an integer")
        filters = {"doc_type": "runbook"}
        domain = str(arguments.get("domain", "")).strip()
        if domain:
            filters["domain"] = domain
        results = gateway.knowledge_index.search(query, filters=filters, limit=raw_limit)
        items = []
        for result in results:
            if hasattr(result, "document"):
                items.append(
                    {
                        "document_id": result.document.id,
                        "title": result.document.title,
                        "version": result.document.version,
                        "source": result.document.source,
                        "synthetic": result.document.synthetic,
                        "score": result.score,
                        "snippets": list(result.snippets),
                        "citations": list(result.citations),
                    }
                )
            else:
                items.append(
                    {
                        "document_id": result.document_id,
                        "title": result.title,
                        "version": result.version,
                        "source": result.source,
                        "synthetic": False,
                        "score": result.score,
                        "snippets": [result.content],
                        "citations": [result.citation],
                    }
                )
        return _observation(
            action,
            "runbook",
            f"Retrieved {len(items)} versioned diagnostic documents with hybrid search.",
            {
                "items": items,
                "retrieval_strategy": (
                    "metadata+bm25+dense+title_dense+document_rrf+cross_encoder_rerank"
                    if results and not hasattr(results[0], "document")
                    else "metadata+bm25+dense+rrf+lightweight_rerank"
                ),
            },
        )
    raise AssertionError(f"Unhandled tool: {action}")
