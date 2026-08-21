from __future__ import annotations

from dataclasses import replace
from datetime import datetime, timedelta, timezone
from pathlib import Path

from sqlalchemy import func, select
from qdrant_client import QdrantClient

from app.experiment_data import (
    DimensionSlice,
    FunnelCounts,
    MaterializedExperimentData,
    OperationalSignal,
)
from app.experiment_store import ExperimentStore, IncidentMemoryRecord, OutboxEventRecord
from app.incident_memory import IncidentMemory, IncidentMemoryIndex, MemoryLifecycle
from app.memory_index import QdrantIncidentMemoryIndex
from app.outbox import OutboxDispatcher
from app.persistent_memory import (
    PersistentIncidentMemoryRepository,
    build_memory_queries,
)


NOW = datetime(2026, 8, 8, tzinfo=timezone.utc)


def make_repository(tmp_path: Path):
    store = ExperimentStore(f"sqlite:///{(tmp_path / 'lifecycle-memory.db').as_posix()}")
    store.init_schema()
    index = IncidentMemoryIndex(dense_encoder=lambda _: [1.0], now=lambda: NOW)
    repository = PersistentIncidentMemoryRepository(store, index=index)
    return store, repository, index


def provisional(memory_id: str, investigation_id: str, *, value: str = "telemetry_loss") -> IncidentMemory:
    return IncidentMemory(
        id=memory_id,
        text=f"Payment telemetry loss explains investigation {investigation_id}.",
        memory_type="provisional_incident",
        verification="provisional",
        confidence=0.72,
        provenance_ids=(f"{investigation_id}_ev_3",),
        tags={
            "product": "forensics",
            "subject": "checkout_payment",
            "predicate": "root_cause",
            "value": value,
            "semantic_key": f"checkout_payment:root_cause:{value}",
        },
        created_at=NOW,
        expires_at=NOW + timedelta(days=7),
    )


def test_three_provisional_repetitions_do_not_promote_to_stable(tmp_path: Path) -> None:
    store, repository, _ = make_repository(tmp_path)

    for index in range(1, 4):
        repository.record(provisional(f"mem_{index}", f"inv_{index}"), investigation_id=f"inv_{index}")

    with store.session_factory() as db:
        records = list(db.scalars(select(IncidentMemoryRecord)))

    assert len(records) == 1
    assert records[0].verification == "provisional"
    assert records[0].memory_type == "provisional_incident"
    assert records[0].support_count == 3
    assert records[0].support_investigation_ids == ["inv_1", "inv_2", "inv_3"]
    assert records[0].verified_support_investigation_ids == []
    assert records[0].expires_at is not None


def test_three_independently_verified_investigations_promote_to_stable(tmp_path: Path) -> None:
    store, repository, _ = make_repository(tmp_path)

    for index in range(1, 4):
        memory = replace(
            provisional(f"mem_verified_{index}", f"inv_{index}"),
            verification="verified",
            memory_type="episodic_incident",
            confidence=0.92,
            expires_at=None,
        )
        repository.record(memory, investigation_id=f"inv_{index}")

    with store.session_factory() as db:
        record = db.scalar(select(IncidentMemoryRecord))

    assert record.verification == "stable"
    assert record.memory_type == "semantic_fact"
    assert record.support_count == 3
    assert record.verified_support_investigation_ids == ["inv_1", "inv_2", "inv_3"]
    assert record.expires_at is None


def test_duplicate_support_is_idempotent_and_outbox_revision_is_unique(tmp_path: Path) -> None:
    store, repository, _ = make_repository(tmp_path)
    memory = provisional("mem_duplicate", "inv_1")

    first = repository.record(memory, investigation_id="inv_1")
    second = repository.record(memory, investigation_id="inv_1")

    assert first.id == second.id
    assert second.support_count == 1
    with store.session_factory() as db:
        assert db.scalar(select(func.count()).select_from(OutboxEventRecord)) == 1
        event = db.scalar(select(OutboxEventRecord))
        assert event.event_type == "memory.index_requested"
        assert event.payload["revision"] == 1


def test_correction_supersedes_old_memory_and_preserves_audit_chain(tmp_path: Path) -> None:
    store, repository, index = make_repository(tmp_path)
    original = repository.record(provisional("mem_wrong", "inv_1"), investigation_id="inv_1")
    repository.index_memory(original.id, revision=original.revision)
    replacement = replace(
        provisional("mem_corrected", "inv_1", value="inventory_depletion"),
        text="Inventory depletion is the corrected root cause.",
        verification="verified",
        memory_type="episodic_incident",
        confidence=1.0,
        expires_at=None,
    )

    corrected = repository.correct(
        original.id,
        replacement,
        investigation_id="inv_1",
        actor_id="analyst_1",
    )
    repository.index_memory(original.id, revision=original.revision + 1)
    repository.index_memory(corrected.id, revision=corrected.revision)

    with store.session_factory() as db:
        old = db.get(IncidentMemoryRecord, original.id)
        new = db.get(IncidentMemoryRecord, corrected.id)
        assert old.verification == "superseded"
        assert new.supersedes_id == old.id
        assert new.tags["corrected_by"] == "analyst_1"
    assert [result.memory.id for result in index.search("inventory corrected")] == [corrected.id]


def test_expired_provisional_memory_is_excluded_but_verified_memory_survives(tmp_path: Path) -> None:
    _, repository, index = make_repository(tmp_path)
    expired = replace(provisional("mem_expired", "inv_old"), expires_at=NOW - timedelta(seconds=1))
    verified = replace(
        provisional("mem_verified", "inv_new", value="release_regression"),
        verification="verified",
        memory_type="episodic_incident",
        expires_at=None,
        created_at=NOW - timedelta(days=90),
    )
    first = repository.record(expired, investigation_id="inv_old")
    second = repository.record(verified, investigation_id="inv_new")
    repository.index_memory(first.id, revision=first.revision)
    repository.index_memory(second.id, revision=second.revision)

    assert [result.memory.id for result in index.search("root cause")] == [second.id]


def test_outbox_index_handler_is_retry_safe_and_rebuilds_from_mysql(tmp_path: Path) -> None:
    store, repository, index = make_repository(tmp_path)
    stored = repository.record(provisional("mem_indexed", "inv_1"), investigation_id="inv_1")

    class Service:
        memory_repository = repository

    dispatcher = OutboxDispatcher(store, Service())
    assert dispatcher.dispatch_pending(aggregate_id="inv_1") == 1
    with store.session_factory.begin() as db:
        event = db.scalar(select(OutboxEventRecord))
        event.status = "pending"
    assert dispatcher.dispatch_pending(aggregate_id="inv_1") == 1
    assert [result.memory.id for result in index.search("telemetry")] == [stored.id]

    replacement_index = IncidentMemoryIndex(dense_encoder=lambda _: [1.0], now=lambda: NOW)
    rebuilt = PersistentIncidentMemoryRepository(store, index=replacement_index).rebuild_index()
    assert rebuilt == 1
    assert [result.memory.id for result in replacement_index.search("telemetry")] == [stored.id]


def test_retrieval_combines_recency_confidence_and_metadata_filters() -> None:
    index = IncidentMemoryIndex(dense_encoder=lambda _: [1.0], now=lambda: NOW)
    older = replace(
        provisional("older", "inv_1"),
        verification="verified",
        memory_type="episodic_incident",
        confidence=0.8,
        created_at=NOW - timedelta(days=180),
        expires_at=None,
    )
    recent = replace(
        provisional("recent", "inv_2"),
        verification="verified",
        memory_type="episodic_incident",
        confidence=0.95,
        created_at=NOW - timedelta(days=1),
        expires_at=None,
    )
    index.upsert(older)
    index.upsert(recent)

    results = index.search(
        "telemetry loss",
        tags={"product": "forensics", "value": "telemetry_loss"},
    )

    assert [result.memory.id for result in results] == ["recent", "older"]
    assert results[0].score > results[1].score


def test_memory_queries_include_metric_segment_and_event_context() -> None:
    control = FunnelCounts(10_000, 4_000, 2_000, 1_000, 900)
    treatment = FunnelCounts(10_000, 3_600, 1_700, 800, 650)
    experiment = MaterializedExperimentData(
        id="exp_query",
        name="Android checkout experiment",
        control=control,
        treatment=treatment,
        slices=(
            DimensionSlice("platform", "android", "control", control),
            DimensionSlice("platform", "android", "treatment", treatment),
        ),
        signals=(
            OperationalSignal(
                "release",
                "Android 6.4.1 rollout",
                "2026-08-20T00:00:00Z",
                {"platform": "android", "version": "6.4.1"},
            ),
        ),
        feedback=(),
        runbooks=(),
    )

    queries = build_memory_queries(experiment)

    assert len(queries) == 3
    assert "payment conversion dropped below control" in queries[0]
    assert "platform=android" in queries[1]
    assert "Android 6.4.1 rollout" in queries[2]


def test_memory_queries_skip_empty_auxiliary_context() -> None:
    control = FunnelCounts(10_000, 4_000, 2_000, 1_000, 900)
    treatment = FunnelCounts(10_000, 3_600, 1_700, 800, 650)
    experiment = MaterializedExperimentData(
        id="exp_sparse_query",
        name="Sparse checkout experiment",
        control=control,
        treatment=treatment,
        slices=(),
        signals=(),
        feedback=(),
        runbooks=(),
    )

    queries = build_memory_queries(experiment)

    assert queries == (
        "Sparse checkout experiment payment conversion dropped below control "
        "(0.0650 vs 0.0900)",
    )


def test_qdrant_memory_index_supports_incremental_hybrid_search_and_rebuild() -> None:
    class TinyEncoder:
        model_name = "tiny"
        dimension = 2

        def encode(self, texts: list[str]) -> list[list[float]]:
            return [
                [1.0, 0.0] if "telemetry" in text.lower() else [0.0, 1.0]
                for text in texts
            ]

    index = QdrantIncidentMemoryIndex(
        client=QdrantClient(":memory:"),
        collection_name="forensics_memories_test",
        dense_encoder=TinyEncoder(),
        now=lambda: NOW,
    )
    telemetry = replace(
        provisional("qdrant_telemetry", "inv_1"),
        verification="verified",
        memory_type="episodic_incident",
        expires_at=None,
    )
    inventory = replace(
        provisional("qdrant_inventory", "inv_2", value="inventory_depletion"),
        text="Inventory depleted during checkout.",
        verification="verified",
        memory_type="episodic_incident",
        expires_at=None,
    )

    index.upsert(telemetry)
    index.upsert(inventory)
    assert [item.memory.id for item in index.search("telemetry", tags={"product": "forensics"})][0] == telemetry.id

    index.rebuild([inventory])
    assert [item.memory.id for item in index.search("telemetry")] == [inventory.id]
