from __future__ import annotations

from datetime import datetime, timedelta, timezone

from app.incident_memory import IncidentMemory, IncidentMemoryIndex, MemoryLifecycle


NOW = datetime(2026, 8, 4, tzinfo=timezone.utc)


def test_objective_tool_fact_starts_provisional_until_independent_support() -> None:
    memory = MemoryLifecycle(now=lambda: NOW).from_observation(
        text="Android 6.4.1 was released at 20:05 UTC.",
        evidence_type="release",
        confidence=0.92,
        provenance_ids=("ev_4",),
        tags={"platform": "android", "metric": "payment_conversion"},
    )

    assert memory.verification == "provisional"
    assert memory.memory_type == "provisional_fact"
    assert memory.expires_at == NOW + timedelta(days=7)


def test_recovery_promotes_diagnosis_but_unverified_hypothesis_expires() -> None:
    lifecycle = MemoryLifecycle(now=lambda: NOW, candidate_ttl_days=7)
    verified = lifecycle.from_diagnosis(
        text="Android checkout release caused payment conversion loss.",
        confidence=0.94,
        evidence_types={"metric", "release", "feedback"},
        provenance_ids=("ev_1", "ev_4", "ev_5"),
        recovery_verified=True,
        tags={"platform": "android"},
    )
    candidate = lifecycle.from_diagnosis(
        text="A payment provider issue may have contributed.",
        confidence=0.55,
        evidence_types={"metric"},
        provenance_ids=("ev_1",),
        recovery_verified=False,
        tags={"platform": "android"},
    )

    assert verified.verification == "verified"
    assert verified.memory_type == "episodic_incident"
    assert candidate.verification == "provisional"
    assert candidate.expires_at == NOW + timedelta(days=7)


def test_recovery_does_not_verify_diagnosis_from_runbook_and_feedback_only() -> None:
    memory = MemoryLifecycle(now=lambda: NOW).from_diagnosis(
        text="A runbook and analyst comment suggest a release regression.",
        confidence=0.95,
        evidence_types={"runbook", "feedback"},
        provenance_ids=("runbook_1", "feedback_1"),
        recovery_verified=True,
        tags={"platform": "android"},
    )

    assert memory.verification == "provisional"
    assert memory.expires_at == NOW + timedelta(days=7)


def test_hybrid_retrieval_combines_lexical_dense_and_verification_weight() -> None:
    def encode(text: str) -> list[float]:
        lowered = text.lower()
        if "checkout" in lowered or "支付" in text:
            return [1.0, 0.0]
        if "inventory" in lowered or "库存" in text:
            return [0.0, 1.0]
        return [0.5, 0.5]

    index = IncidentMemoryIndex(dense_encoder=encode, now=lambda: NOW)
    index.add(
        IncidentMemory(
            id="mem_android",
            text="Android 支付失败与客户端发布相关",
            memory_type="episodic_incident",
            verification="verified",
            confidence=0.94,
            provenance_ids=("ev_1",),
            tags={"platform": "android"},
            created_at=NOW,
        )
    )
    index.add(
        IncidentMemory(
            id="mem_inventory",
            text="Inventory shortage reduced order conversion",
            memory_type="candidate_hypothesis",
            verification="candidate",
            confidence=0.7,
            provenance_ids=("ev_2",),
            tags={"platform": "web"},
            created_at=NOW,
            expires_at=NOW + timedelta(days=1),
        )
    )

    results = index.search("checkout regression", tags={"platform": "android"}, limit=2)

    assert [result.memory.id for result in results] == ["mem_android"]
    assert results[0].dense_rank == 1
    assert results[0].verification_label == "verified"


def test_expired_candidate_is_not_retrieved() -> None:
    index = IncidentMemoryIndex(dense_encoder=lambda _: [1.0], now=lambda: NOW)
    index.add(
        IncidentMemory(
            id="expired",
            text="Old unverified hypothesis",
            memory_type="candidate_hypothesis",
            verification="candidate",
            confidence=0.4,
            provenance_ids=("ev_1",),
            tags={},
            created_at=NOW - timedelta(days=10),
            expires_at=NOW - timedelta(days=3),
        )
    )

    assert index.search("hypothesis") == []


def test_consolidation_promotes_duplicate_and_preserves_provenance() -> None:
    index = IncidentMemoryIndex(dense_encoder=lambda _: [1.0], now=lambda: NOW)
    candidate = IncidentMemory(
        id="candidate",
        text="Android checkout release caused payment loss",
        memory_type="candidate_hypothesis",
        verification="candidate",
        confidence=0.6,
        provenance_ids=("ev_1",),
        tags={"subject": "checkout", "predicate": "root_cause", "value": "release"},
        created_at=NOW,
        expires_at=NOW + timedelta(days=7),
    )
    verified = IncidentMemory(
        id="verified",
        text="Android checkout release caused payment loss",
        memory_type="episodic_incident",
        verification="verified",
        confidence=0.95,
        provenance_ids=("ev_2", "ev_3"),
        tags={"subject": "checkout", "predicate": "root_cause", "value": "release"},
        created_at=NOW,
    )

    index.add(candidate)
    result = index.consolidate(verified)

    assert result.conflict_ids == ()
    assert result.memory.verification == "verified"
    assert result.memory.provenance_ids == ("ev_1", "ev_2", "ev_3")
    assert [item.memory.id for item in index.search("checkout")] == ["verified"]


def test_conflicting_verified_facts_are_flagged_for_review() -> None:
    index = IncidentMemoryIndex(dense_encoder=lambda _: [1.0], now=lambda: NOW)
    first = IncidentMemory(
        id="first",
        text="Root cause was release regression",
        memory_type="episodic_incident",
        verification="verified",
        confidence=0.9,
        provenance_ids=("ev_1",),
        tags={"subject": "checkout", "predicate": "root_cause", "value": "release"},
        created_at=NOW,
    )
    second = IncidentMemory(
        id="second",
        text="Root cause was inventory depletion",
        memory_type="episodic_incident",
        verification="verified",
        confidence=0.91,
        provenance_ids=("ev_2",),
        tags={"subject": "checkout", "predicate": "root_cause", "value": "inventory"},
        created_at=NOW,
    )

    index.add(first)
    result = index.consolidate(second)

    assert result.conflict_ids == ("first",)
    assert result.requires_human_review is True
