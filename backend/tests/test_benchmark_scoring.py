from __future__ import annotations

import math

import pytest

from benchmarks.forensics.scoring.calibration import brier_score, expected_calibration_error
from benchmarks.forensics.scoring.classification import accuracy, macro_f1, precision_recall_f1
from benchmarks.forensics.scoring.reliability import pass_to_k, percentile_summary
from benchmarks.forensics.scoring.retrieval import mean_reciprocal_rank, ndcg_at_k, recall_at_k
from benchmarks.forensics.scoring.statistics import (
    paired_bootstrap_delta,
    paired_cluster_bootstrap_delta,
    wilson_interval,
)


def test_classification_metrics_match_hand_calculation() -> None:
    expected = ["a", "a", "b", "b"]
    predicted = ["a", "b", "b", "b"]

    assert accuracy(expected, predicted) == pytest.approx(0.75)
    assert macro_f1(expected, predicted) == pytest.approx((2 / 3 + 0.8) / 2)
    assert precision_recall_f1({"ev1", "ev2"}, {"ev2", "ev3"}) == pytest.approx((0.5, 0.5, 0.5))


def test_retrieval_metrics_match_ranked_relevance() -> None:
    rankings = [["d2", "d1", "d3"], ["d4", "d5"]]
    relevant = [{"d1"}, {"d4", "d6"}]

    assert recall_at_k(rankings, relevant, 2) == pytest.approx(0.75)
    assert mean_reciprocal_rank(rankings, relevant) == pytest.approx(0.75)
    assert 0.0 < ndcg_at_k(rankings, relevant, 3) <= 1.0


def test_calibration_metrics_penalize_confident_errors() -> None:
    probabilities = [0.9, 0.8, 0.2, 0.1]
    outcomes = [1, 0, 1, 0]

    assert brier_score(probabilities, outcomes) == pytest.approx(0.325)
    assert expected_calibration_error(probabilities, outcomes, bins=2) == pytest.approx(0.35)


def test_wilson_interval_contains_observed_rate() -> None:
    low, high = wilson_interval(successes=42, total=60)

    assert low < 0.7 < high
    assert 0.0 <= low <= high <= 1.0


def test_paired_bootstrap_is_deterministic_and_centred_on_delta() -> None:
    baseline = [0.0, 1.0, 0.0, 1.0]
    current = [1.0, 1.0, 1.0, 1.0]

    first = paired_bootstrap_delta(baseline, current, samples=2_000, seed=42)
    second = paired_bootstrap_delta(baseline, current, samples=2_000, seed=42)

    assert first == second
    assert first.point == pytest.approx(0.5)
    assert first.low <= first.point <= first.high


def test_cluster_bootstrap_resamples_semantic_groups() -> None:
    result = paired_cluster_bootstrap_delta(
        [0.0, 0.0, 1.0, 1.0],
        [1.0, 1.0, 1.0, 1.0],
        clusters=["a", "a", "b", "b"],
        samples=500,
        seed=7,
    )

    assert result.point == pytest.approx(0.5)
    assert result.low <= result.point <= result.high


def test_cluster_bootstrap_point_is_macro_average_for_unequal_groups() -> None:
    result = paired_cluster_bootstrap_delta(
        [0.0, 0.0, 0.0],
        [1.0, 1.0, 0.0],
        clusters=["large", "large", "small"],
        samples=500,
        seed=8,
    )

    assert result.point == pytest.approx(0.5)


def test_pass_to_k_groups_repeats_by_case() -> None:
    outcomes = {
        "case-a": [True, True, True],
        "case-b": [True, False, True],
        "case-c": [False, False, False],
    }

    assert pass_to_k(outcomes, 1) == pytest.approx(2 / 3)
    assert pass_to_k(outcomes, 3) == pytest.approx(1 / 3)


def test_percentile_summary_reports_tail_without_extra_dependency() -> None:
    summary = percentile_summary([1.0, 2.0, 3.0, 100.0])

    assert summary["mean"] == pytest.approx(26.5)
    assert summary["median"] == pytest.approx(2.5)
    assert math.isclose(summary["p95"], 85.45)
