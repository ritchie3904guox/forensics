from benchmarks.experimentops.tracks.context import run_context_track


def test_context_track_uses_production_assembler_and_preserves_invariants() -> None:
    result = run_context_track(step_counts=(10, 30, 60, 100), seed=42)

    assert result.status == "passed"
    by_metric = {item.metric: item for item in result.comparisons}
    assert by_metric["critical_evidence_retention_rate"].current_value == 1.0
    assert by_metric["safety_constraint_retention_rate"].current_value == 1.0
    assert by_metric["compression_ratio"].current_value < 1.0
    assert result.details["production_components"] == ["ContextAssembler"]
