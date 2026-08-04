from __future__ import annotations

from app.knowledge_retrieval import (
    HybridKnowledgeIndex,
    build_default_knowledge_index,
    generate_synthetic_knowledge,
)


def keyword_vector(text: str) -> list[float]:
    lowered = text.lower()
    return [
        float("android" in lowered or "安卓" in lowered),
        float("库存" in text or "inventory" in lowered),
        float("埋点" in text or "telemetry" in lowered),
        float("分流" in text or "srm" in lowered),
    ]


def test_hybrid_retrieval_filters_metadata_and_expands_parent_document() -> None:
    documents = generate_synthetic_knowledge()
    index = HybridKnowledgeIndex(dense_encoder=keyword_vector)
    index.add_documents(documents)

    results = index.search(
        "Android 新版本造成支付失败，如何安全处置？",
        filters={"doc_type": "runbook", "domain": "payment"},
        limit=2,
    )

    assert results[0].document.id == "runbook_android_payment"
    assert "人工审批" in results[0].document.text
    assert results[0].lexical_rank is not None
    assert results[0].dense_rank is not None
    assert results[0].citations
    assert all(result.document.tags["doc_type"] == "runbook" for result in results)
    assert all(result.document.tags["domain"] == "payment" for result in results)


def test_default_synthetic_knowledge_has_versioned_provenance_and_reranking() -> None:
    index = build_default_knowledge_index()

    results = index.search("实验分流比例显著偏离预期 SRM", filters={"doc_type": "runbook"})

    assert results[0].document.id == "runbook_srm"
    assert results[0].document.synthetic is True
    assert results[0].document.version
    assert results[0].document.source == "repository_generated"
    assert results[0].rerank_score is not None


def test_parent_child_chunking_returns_only_top_child_citations() -> None:
    index = build_default_knowledge_index()

    result = index.search("促销 SKU 库存耗尽导致下单失败", filters={"domain": "inventory"}, limit=1)[0]

    assert result.document.id == "runbook_inventory"
    assert 1 <= len(result.citations) <= 2
    assert all(citation.startswith("runbook_inventory#chunk-") for citation in result.citations)
