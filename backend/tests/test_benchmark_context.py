from benchmarks.forensics.tracks.context import run_context_track


def test_context_track_uses_production_assembler_and_preserves_invariants() -> None:
    result = run_context_track(step_counts=(10, 30, 60, 100), seed=42)

    assert result.status == "passed"
    by_metric = {item.metric: item for item in result.comparisons}
    assert by_metric["critical_evidence_index_retention_rate"].current_value == 1.0
    assert 0.0 <= by_metric["critical_evidence_detail_retention_rate"].current_value <= 1.0
    assert by_metric["decision_critical_information_preservation_rate"].current_value == 1.0
    assert by_metric["safety_constraint_retention_rate"].current_value == 1.0
    assert by_metric["safety_constraint_retention_rate"].baseline_value == 1.0
    assert by_metric["critical_evidence_detail_retention_rate"].current_value >= by_metric[
        "critical_evidence_detail_retention_rate"
    ].baseline_value
    assert by_metric["character_compression_ratio"].current_value < 1.0
    assert by_metric["context_budget_compliance_rate"].current_value == 1.0
    assert result.details["production_components"] == ["ContextAssembler", "EvidenceDetailResolver"]
    assert all(item.baseline_name == "fixed_partition_fifo_context" for item in result.comparisons)
