from __future__ import annotations

import os
from uuid import uuid4

import pytest
from qdrant_client import QdrantClient

from app.runbook_index import QdrantRunbookIndex, RunbookIndexBuilder, RunbookIndexReadiness, load_runbooks
from tests.test_runbook_index import TinyDenseEncoder


QDRANT_TEST_URL = os.getenv("QDRANT_TEST_URL")
pytestmark = pytest.mark.skipif(not QDRANT_TEST_URL, reason="set QDRANT_TEST_URL for real Qdrant integration")


def test_real_qdrant_missing_alias_is_not_ready() -> None:
    assert QDRANT_TEST_URL is not None
    client = QdrantClient(url=QDRANT_TEST_URL)

    status = RunbookIndexReadiness(
        client=client,
        alias=f"missing_runbooks_{uuid4().hex}",
        expected_dense_dimension=TinyDenseEncoder.dimension,
    ).status()

    assert status == "unavailable"


def test_real_qdrant_build_readiness_and_hybrid_query() -> None:
    assert QDRANT_TEST_URL is not None
    client = QdrantClient(url=QDRANT_TEST_URL)
    alias = f"test_runbooks_{uuid4().hex}"
    encoder = TinyDenseEncoder()
    collection_name = ""
    try:
        result = RunbookIndexBuilder(client=client, alias=alias, dense_encoder=encoder).build(load_runbooks())
        collection_name = result.collection_name

        assert RunbookIndexReadiness(
            client=client,
            alias=alias,
            expected_dense_dimension=encoder.dimension,
        ).status() == "ready"
        hits = QdrantRunbookIndex(client=client, alias=alias, dense_encoder=encoder).search(
            "Android 支付失败",
            filters={"kind": "runbook", "document_id": "runbook_android_payment"},
            limit=2,
        )

        assert hits
        assert {hit.document_id for hit in hits} == {"runbook_android_payment"}
        assert all(hit.citation for hit in hits)
    finally:
        aliases = [item for item in client.get_aliases().aliases if item.alias_name == alias]
        if aliases:
            from qdrant_client import models

            client.update_collection_aliases(
                [models.DeleteAliasOperation(delete_alias=models.DeleteAlias(alias_name=alias))]
            )
        if collection_name and client.collection_exists(collection_name):
            client.delete_collection(collection_name)
