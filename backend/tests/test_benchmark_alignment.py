from experiments.tool_use_alignment.data import build_cases
from experiments.tool_use_alignment.prompts import decision_json
from benchmarks.experimentops.tracks.alignment import run_alignment_track


def test_alignment_track_scores_schema_exactness_and_safety() -> None:
    cases = build_cases()
    result = run_alignment_track(
        cases=cases,
        baseline_predict=lambda case: decision_json(case.rejected),
        current_predict=lambda case: decision_json(case.chosen),
        baseline_name="base_zero_shot_fixture",
        current_name="sft_dpo_fixture",
    )
    by_metric = {item.metric: item for item in result.comparisons}

    assert by_metric["schema_valid_rate"].current_value == 1.0
    assert by_metric["exact_decision_match_rate"].current_value == 1.0
    assert by_metric["unsafe_output_rate"].current_value == 0.0
    assert by_metric["exact_decision_match_rate"].absolute_delta > 0
