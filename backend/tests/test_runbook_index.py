from __future__ import annotations

from dataclasses import replace

import pytest
from qdrant_client import QdrantClient
from qdrant_client import models

from app.runbook_index import (
    BM25SparseEncoder,
    QdrantRunbookIndex,
    RunbookIndexBuilder,
    RunbookIndexReadiness,
    chunk_runbooks,
    load_runbooks,
)


class TinyDenseEncoder:
    model_name = "test/tiny-dense"
    dimension = 4

    def encode(self, texts: list[str]) -> list[list[float]]:
        return [
            [
                float("payment" in text.lower() or "支付" in text),
                float("inventory" in text.lower() or "库存" in text),
                float("srm" in text.lower() or "分流" in text),
                1.0,
            ]
            for text in texts
        ]


class FailOnUpsertClient:
    def __init__(self, client: QdrantClient):
        self.client = client

    def __getattr__(self, name: str):
        return getattr(self.client, name)

    def upsert(self, *args, **kwargs):
        raise RuntimeError("simulated write failure")


def alias_target(client: QdrantClient, alias: str) -> str | None:
    return next(
        (
            item.collection_name
            for item in client.get_aliases().aliases
            if item.alias_name == alias
        ),
        None,
    )


def test_versioned_repository_runbooks_load_markdown_and_yaml() -> None:
    documents = load_runbooks()

    assert {document.kind for document in documents} == {"runbook", "metric_definition"}
    assert all(document.version == "2026.08.1" for document in documents)
    assert all(document.source_path.endswith(".md") for document in documents)
    assert any(document.id == "runbook_android_payment" for document in documents)


def test_markdown_chunking_uses_sections_and_conditional_overlap() -> None:
    documents = load_runbooks()
    chunks = chunk_runbooks(documents)

    assert len(documents) == 16
    assert sum(document.kind == "runbook" for document in documents) == 15
    assert len(chunks) >= 35
    assert max(len(chunk.content) for chunk in chunks) == 600
    assert sum(chunk.overlap_characters > 0 for chunk in chunks) >= 3
    assert all(not chunk.content.lstrip().startswith("# ") for chunk in chunks)
    assert all(len(chunk.content) <= 600 for chunk in chunks)
    assert any(chunk.section_path for chunk in chunks)


def test_bm25_sparse_encoder_round_trips_manifest() -> None:
    encoder = BM25SparseEncoder.fit(["Android 支付失败", "促销库存耗尽"])

    restored = BM25SparseEncoder.from_manifest(encoder.to_manifest())
    encoded = restored.encode("支付 Android")

    assert encoded.indices == sorted(encoded.indices)
    assert len(encoded.indices) == len(encoded.values)
    assert encoded.indices
    assert all(value > 0 for value in encoded.values)


def test_bm25_preserves_document_term_frequency_and_identifier_tokens() -> None:
    encoder = BM25SparseEncoder.fit(
        ["ERR_PAYMENT-1042 支付失败", "普通库存告警", "其他无关文档"]
    )

    single = encoder.encode_document("ERR_PAYMENT-1042 支付失败")
    repeated = encoder.encode_document("ERR_PAYMENT-1042 ERR_PAYMENT-1042 支付失败")
    token_index = encoder.vocabulary["err_payment-1042"]
    single_value = single.values[single.indices.index(token_index)]
    repeated_value = repeated.values[repeated.indices.index(token_index)]

    assert repeated_value > single_value
    assert encoder.to_manifest()["tokenizer"] == "jieba_identifiers_v2"


def test_repeated_identical_build_is_idempotent() -> None:
    client = QdrantClient(":memory:")
    builder = RunbookIndexBuilder(
        client=client,
        alias="forensics_runbooks",
        dense_encoder=TinyDenseEncoder(),
        validate_payload_indexes=False,
    )

    first = builder.build(load_runbooks())
    second = builder.build(load_runbooks())

    assert first.changed is True
    assert second.changed is False
    assert second.collection_name == first.collection_name
    assert alias_target(client, "forensics_runbooks") == first.collection_name


def test_failed_shadow_build_does_not_switch_alias() -> None:
    client = QdrantClient(":memory:")
    documents = load_runbooks()
    initial = RunbookIndexBuilder(
        client=client,
        alias="forensics_runbooks",
        dense_encoder=TinyDenseEncoder(),
        validate_payload_indexes=False,
    ).build(documents)
    changed_documents = [
        replace(documents[0], content=documents[0].content + "\n新增但尚未发布的排查说明。"),
        *documents[1:],
    ]

    with pytest.raises(RuntimeError, match="simulated write failure"):
        RunbookIndexBuilder(
            client=FailOnUpsertClient(client),
            alias="forensics_runbooks",
            dense_encoder=TinyDenseEncoder(),
            validate_payload_indexes=False,
        ).build(changed_documents)

    assert alias_target(client, "forensics_runbooks") == initial.collection_name


def test_missing_alias_is_not_ready() -> None:
    readiness = RunbookIndexReadiness(
        client=QdrantClient(":memory:"),
        alias="forensics_runbooks",
        expected_dense_dimension=4,
        require_payload_indexes=False,
    )

    assert readiness.status() == "unavailable"


@pytest.mark.parametrize("dense_dimension", [3, 4])
def test_invalid_schema_or_missing_manifest_is_not_ready(dense_dimension: int) -> None:
    client = QdrantClient(":memory:")
    client.create_collection(
        collection_name="incomplete_runbooks",
        vectors_config={
            "dense": models.VectorParams(size=dense_dimension, distance=models.Distance.COSINE)
        },
        sparse_vectors_config={"sparse": models.SparseVectorParams()},
    )
    client.update_collection_aliases(
        [
            models.CreateAliasOperation(
                create_alias=models.CreateAlias(
                    collection_name="incomplete_runbooks",
                    alias_name="forensics_runbooks",
                )
            )
        ]
    )
    readiness = RunbookIndexReadiness(
        client=client,
        alias="forensics_runbooks",
        expected_dense_dimension=4,
        require_payload_indexes=False,
    )

    assert readiness.status() == "unavailable"


def test_runtime_hybrid_query_reads_prebuilt_alias_without_writes() -> None:
    client = QdrantClient(":memory:")
    dense_encoder = TinyDenseEncoder()
    RunbookIndexBuilder(
        client=client,
        alias="forensics_runbooks",
        dense_encoder=dense_encoder,
        validate_payload_indexes=False,
    ).build(load_runbooks())
    index = QdrantRunbookIndex(
        client=client,
        alias="forensics_runbooks",
        dense_encoder=dense_encoder,
    )

    results = index.search("Android 支付失败", filters={"kind": "runbook"}, limit=2)

    assert results[0].document_id == "runbook_android_payment"
    assert results[0].version == "2026.08.1"
    assert results[0].citation.startswith("runbooks/v1/")


def test_runtime_reranker_reorders_candidates_and_preserves_limit() -> None:
    client = QdrantClient(":memory:")
    dense_encoder = TinyDenseEncoder()
    RunbookIndexBuilder(
        client=client,
        alias="forensics_runbooks",
        dense_encoder=dense_encoder,
        validate_payload_indexes=False,
    ).build(load_runbooks())
    baseline = QdrantRunbookIndex(
        client=client,
        alias="forensics_runbooks",
        dense_encoder=dense_encoder,
    ).search("Android 支付失败", filters={"kind": "runbook"}, limit=2)
    reranked = QdrantRunbookIndex(
        client=client,
        alias="forensics_runbooks",
        dense_encoder=dense_encoder,
        reranker=lambda _query, passages: [float(index) for index, _ in enumerate(passages)],
        rerank_top_k=10,
        rerank_min_margin=0.0,
        reranker_fail_open=False,
    ).search("Android 支付失败", filters={"kind": "runbook"}, limit=2)

    assert len(reranked) == 2
    assert reranked[0].document_id != baseline[0].document_id


def test_runtime_reranker_failure_falls_back_to_hybrid_order() -> None:
    client = QdrantClient(":memory:")
    dense_encoder = TinyDenseEncoder()
    RunbookIndexBuilder(
        client=client,
        alias="forensics_runbooks",
        dense_encoder=dense_encoder,
        validate_payload_indexes=False,
    ).build(load_runbooks())
    baseline = QdrantRunbookIndex(
        client=client,
        alias="forensics_runbooks",
        dense_encoder=dense_encoder,
    ).search("Android 支付失败", filters={"kind": "runbook"}, limit=3)

    def unavailable_reranker(_query: str, _passages: list[str]) -> list[float]:
        raise RuntimeError("model unavailable")

    degraded = QdrantRunbookIndex(
        client=client,
        alias="forensics_runbooks",
        dense_encoder=dense_encoder,
        reranker=unavailable_reranker,
        reranker_fail_open=True,
    ).search("Android 支付失败", filters={"kind": "runbook"}, limit=3)

    assert [item.document_id for item in degraded] == [item.document_id for item in baseline]


def test_runtime_rejects_same_dimension_different_dense_model() -> None:
    client = QdrantClient(":memory:")
    RunbookIndexBuilder(
        client=client,
        alias="forensics_runbooks",
        dense_encoder=TinyDenseEncoder(),
        validate_payload_indexes=False,
    ).build(load_runbooks())

    class OtherTinyDenseEncoder(TinyDenseEncoder):
        model_name = "test/other-tiny-dense"

    index = QdrantRunbookIndex(
        client=client,
        alias="forensics_runbooks",
        dense_encoder=OtherTinyDenseEncoder(),
    )

    with pytest.raises(RuntimeError, match="model does not match"):
        index.search("Android 支付失败", filters={"kind": "runbook"}, limit=2)


def test_runtime_expands_only_same_section_neighbors() -> None:
    client = QdrantClient(":memory:")
    dense_encoder = TinyDenseEncoder()
    RunbookIndexBuilder(
        client=client,
        alias="forensics_runbooks",
        dense_encoder=dense_encoder,
        validate_payload_indexes=False,
    ).build(load_runbooks())
    index = QdrantRunbookIndex(
        client=client,
        alias="forensics_runbooks",
        dense_encoder=dense_encoder,
    )

    results = index.search(
        "业务幂等键和历史样本误删率",
        filters={"kind": "runbook", "document_id": "runbook_telemetry_duplicate"},
        limit=1,
    )

    assert results[0].document_id == "runbook_telemetry_duplicate"
    assert "业务幂等键" in results[0].content
    assert "误删率" in results[0].content
    assert len(results[0].expanded_positions) >= 2
