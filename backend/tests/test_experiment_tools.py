from __future__ import annotations

import pytest

from app.experiment_domain import ScenarioType
from app.experiment_statistics import compare_conversion_rates, sample_ratio_test
from app.experiment_tools import ScenarioGateway, execute_tool, tool_catalog
from app.tool_registry import ToolArgumentError
from app.simulator import generate_scenario


def test_conversion_comparison_detects_material_drop() -> None:
    result = compare_conversion_rates(800, 10_000, 500, 10_000)

    assert result.control_rate == pytest.approx(0.08)
    assert result.treatment_rate == pytest.approx(0.05)
    assert result.relative_change == pytest.approx(-0.375)
    assert result.p_value < 0.001
    assert result.significant is True


def test_sample_ratio_test_distinguishes_balanced_and_skewed_traffic() -> None:
    balanced = sample_ratio_test(10_000, 10_000)
    skewed = sample_ratio_test(14_000, 6_000)

    assert balanced.p_value == pytest.approx(1.0)
    assert balanced.mismatch is False
    assert skewed.p_value < 0.001
    assert skewed.mismatch is True


def test_diagnostic_tool_catalog_contains_only_bounded_actions() -> None:
    names = {tool.name for tool in tool_catalog()}

    assert names == {
        "get_experiment_summary",
        "query_funnel_metrics",
        "slice_metrics",
        "check_sample_ratio",
        "list_recent_releases",
        "search_user_feedback",
        "check_business_events",
        "search_runbooks",
    }


def test_tools_return_evidence_without_hidden_root_cause() -> None:
    scenario = generate_scenario(ScenarioType.ANDROID_PAYMENT_REGRESSION, seed=3107, split="test")
    gateway = ScenarioGateway(scenario)

    release = execute_tool(gateway, "list_recent_releases", {"platform": "android", "hours": 6})
    slices = execute_tool(gateway, "slice_metrics", {"dimension": "platform"})

    assert release.evidence_type == "release"
    assert release.payload["items"][0]["details"]["version"] == "6.4.1"
    assert any(item["value"] == "android" for item in slices.payload["items"])
    assert "android_payment_regression" not in str(release.payload)
    assert "hidden_root_cause" not in str(slices.payload)


def test_unknown_tool_and_dimension_are_rejected() -> None:
    scenario = generate_scenario(ScenarioType.NORMAL_FLUCTUATION, seed=3000, split="test")
    gateway = ScenarioGateway(scenario)

    with pytest.raises(ValueError, match="Unknown tool"):
        execute_tool(gateway, "delete_experiment", {})
    with pytest.raises(ToolArgumentError, match="Invalid arguments for slice_metrics"):
        execute_tool(gateway, "slice_metrics", {"dimension": "secret_label"})


def test_runbook_tool_uses_hybrid_retrieval_and_returns_citations() -> None:
    scenario = generate_scenario(ScenarioType.ANDROID_PAYMENT_REGRESSION, seed=3108, split="test")
    gateway = ScenarioGateway(scenario)

    observation = execute_tool(
        gateway,
        "search_runbooks",
        {"query": "Android 新版本支付失败", "domain": "payment", "limit": 2},
    )

    assert observation.payload["items"][0]["document_id"] == "runbook_android_payment"
    assert observation.payload["items"][0]["citations"]
    assert observation.payload["retrieval_strategy"] == (
        "metadata+bm25+dense+rrf+lightweight_rerank"
    )
