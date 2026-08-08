from __future__ import annotations

from collections import Counter
from dataclasses import dataclass
from hashlib import sha256
import json
from math import log
from pathlib import Path
import re
from typing import Any, Mapping, Protocol, Sequence
from uuid import NAMESPACE_URL, uuid4, uuid5

import jieba
import yaml
from qdrant_client import QdrantClient, models


DENSE_VECTOR_NAME = "dense"
SPARSE_VECTOR_NAME = "sparse"
MANIFEST_SCHEMA_VERSION = 1
MANIFEST_KIND = "index_manifest"
PAYLOAD_INDEXES: dict[str, models.PayloadSchemaType] = {
    "kind": models.PayloadSchemaType.KEYWORD,
    "document_id": models.PayloadSchemaType.KEYWORD,
    "version": models.PayloadSchemaType.KEYWORD,
    "tags.domain": models.PayloadSchemaType.KEYWORD,
    "tags.scenario": models.PayloadSchemaType.KEYWORD,
}


class DenseEncoder(Protocol):
    model_name: str
    dimension: int

    def encode(self, texts: list[str]) -> list[list[float]]: ...


@dataclass(frozen=True)
class RunbookDocument:
    id: str
    title: str
    kind: str
    version: str
    source: str
    source_path: str
    tags: dict[str, str]
    content: str


@dataclass(frozen=True)
class RunbookChunk:
    id: str
    document_id: str
    title: str
    kind: str
    version: str
    source: str
    source_path: str
    tags: dict[str, str]
    position: int
    content: str

    @property
    def citation(self) -> str:
        return f"{self.source_path}#{self.id}"


@dataclass(frozen=True)
class SparseEncoding:
    indices: list[int]
    values: list[float]


@dataclass(frozen=True)
class RunbookBuildResult:
    changed: bool
    collection_name: str
    manifest_hash: str
    document_count: int
    chunk_count: int


@dataclass(frozen=True)
class RunbookSearchResult:
    document_id: str
    title: str
    content: str
    version: str
    source: str
    citation: str
    score: float
    tags: dict[str, str]


def default_runbook_root() -> Path:
    return Path(__file__).resolve().parents[1] / "runbooks"


def load_runbooks(root: Path | str | None = None) -> list[RunbookDocument]:
    source_root = Path(root) if root is not None else default_runbook_root()
    catalog_path = source_root / "v1" / "catalog.yaml"
    catalog = yaml.safe_load(catalog_path.read_text(encoding="utf-8"))
    if not isinstance(catalog, dict) or catalog.get("schema_version") != 1:
        raise ValueError(f"Unsupported Runbook catalog schema: {catalog_path}")
    version = str(catalog.get("version", "")).strip()
    if not version:
        raise ValueError(f"Runbook catalog version is required: {catalog_path}")
    documents: list[RunbookDocument] = []
    seen_ids: set[str] = set()
    for entry in catalog.get("documents", []):
        document_id = str(entry["id"])
        if document_id in seen_ids:
            raise ValueError(f"Duplicate Runbook document id: {document_id}")
        seen_ids.add(document_id)
        relative_path = Path("v1") / str(entry["file"])
        content = (source_root / relative_path).read_text(encoding="utf-8").strip()
        if not content:
            raise ValueError(f"Runbook document is empty: {relative_path.as_posix()}")
        documents.append(
            RunbookDocument(
                id=document_id,
                title=str(entry["title"]),
                kind=str(entry["kind"]),
                version=version,
                source=str(entry.get("source", "repository")),
                source_path=f"runbooks/{relative_path.as_posix()}",
                tags={str(key): str(value) for key, value in dict(entry.get("tags", {})).items()},
                content=content,
            )
        )
    if not documents:
        raise ValueError(f"Runbook catalog contains no documents: {catalog_path}")
    return documents


def chunk_runbooks(documents: Sequence[RunbookDocument], *, max_characters: int = 480) -> list[RunbookChunk]:
    chunks: list[RunbookChunk] = []
    for document in documents:
        paragraphs = [part.strip() for part in re.split(r"\n\s*\n", document.content) if part.strip()]
        parts: list[str] = []
        for paragraph in paragraphs:
            parts.extend(
                paragraph[offset : offset + max_characters]
                for offset in range(0, len(paragraph), max_characters)
            )
        chunks.extend(
            RunbookChunk(
                id=f"{document.id}#chunk-{position}",
                document_id=document.id,
                title=document.title,
                kind=document.kind,
                version=document.version,
                source=document.source,
                source_path=document.source_path,
                tags=document.tags,
                position=position,
                content=content,
            )
            for position, content in enumerate(parts, start=1)
        )
    return chunks


def _bm25_tokens(text: str) -> list[str]:
    tokens = [token.strip().lower() for token in jieba.cut_for_search(text) if token.strip()]
    return tokens or ["__empty__"]


class BM25SparseEncoder:
    def __init__(
        self,
        *,
        vocabulary: Mapping[str, int],
        idf: Mapping[str, float],
        average_document_length: float,
        k1: float = 1.5,
        b: float = 0.75,
    ):
        self.vocabulary = dict(vocabulary)
        self.idf = dict(idf)
        self.average_document_length = average_document_length
        self.k1 = k1
        self.b = b

    @classmethod
    def fit(cls, texts: Sequence[str], *, k1: float = 1.5, b: float = 0.75) -> "BM25SparseEncoder":
        tokenized = [_bm25_tokens(text) for text in texts]
        document_count = len(tokenized)
        if not document_count:
            raise ValueError("BM25 requires at least one document")
        document_frequency: Counter[str] = Counter()
        for tokens in tokenized:
            document_frequency.update(set(tokens))
        vocabulary = {token: index for index, token in enumerate(sorted(document_frequency))}
        idf = {
            token: log(1.0 + (document_count - frequency + 0.5) / (frequency + 0.5))
            for token, frequency in document_frequency.items()
        }
        average_length = sum(len(tokens) for tokens in tokenized) / document_count
        return cls(
            vocabulary=vocabulary,
            idf=idf,
            average_document_length=average_length,
            k1=k1,
            b=b,
        )

    def encode(self, text: str) -> SparseEncoding:
        tokens = _bm25_tokens(text)
        frequencies = Counter(token for token in tokens if token in self.vocabulary)
        length_normalizer = self.k1 * (
            1.0 - self.b + self.b * len(tokens) / max(self.average_document_length, 1.0)
        )
        weighted = sorted(
            (
                self.vocabulary[token],
                self.idf[token] * frequency * (self.k1 + 1.0) / (frequency + length_normalizer),
            )
            for token, frequency in frequencies.items()
        )
        return SparseEncoding(
            indices=[index for index, _ in weighted],
            values=[float(value) for _, value in weighted],
        )

    def to_manifest(self) -> dict[str, Any]:
        return {
            "name": "bm25",
            "vocabulary": self.vocabulary,
            "idf": self.idf,
            "average_document_length": self.average_document_length,
            "k1": self.k1,
            "b": self.b,
        }

    @classmethod
    def from_manifest(cls, manifest: Mapping[str, Any]) -> "BM25SparseEncoder":
        if manifest.get("name") != "bm25":
            raise ValueError("Unsupported sparse encoder manifest")
        return cls(
            vocabulary={str(key): int(value) for key, value in dict(manifest["vocabulary"]).items()},
            idf={str(key): float(value) for key, value in dict(manifest["idf"]).items()},
            average_document_length=float(manifest["average_document_length"]),
            k1=float(manifest["k1"]),
            b=float(manifest["b"]),
        )


def manifest_point_id(alias: str) -> str:
    return str(uuid5(NAMESPACE_URL, f"{alias}:runbook-index-manifest"))


def _content_hash(documents: Sequence[RunbookDocument], dense_encoder: DenseEncoder) -> str:
    payload = {
        "manifest_schema_version": MANIFEST_SCHEMA_VERSION,
        "dense_model": dense_encoder.model_name,
        "dense_dimension": dense_encoder.dimension,
        "documents": [
            {
                "id": document.id,
                "title": document.title,
                "kind": document.kind,
                "version": document.version,
                "source": document.source,
                "source_path": document.source_path,
                "tags": document.tags,
                "content": document.content,
            }
            for document in sorted(documents, key=lambda item: item.id)
        ],
    }
    canonical = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return sha256(canonical.encode("utf-8")).hexdigest()


def _alias_target(client: Any, alias: str) -> str | None:
    return next(
        (
            item.collection_name
            for item in client.get_aliases().aliases
            if item.alias_name == alias
        ),
        None,
    )


def read_manifest(client: Any, collection_name: str, alias: str) -> dict[str, Any] | None:
    records = client.retrieve(
        collection_name=collection_name,
        ids=[manifest_point_id(alias)],
        with_payload=True,
        with_vectors=False,
    )
    if not records or records[0].payload is None:
        return None
    payload = dict(records[0].payload)
    manifest = payload.get("manifest")
    return dict(manifest) if payload.get("kind") == MANIFEST_KIND and isinstance(manifest, dict) else None


def validate_runbook_collection(
    client: Any,
    collection_name: str,
    alias: str,
    expected_dense_dimension: int,
    *,
    require_payload_indexes: bool = True,
) -> dict[str, Any]:
    info = client.get_collection(collection_name)
    vectors = info.config.params.vectors
    dense = vectors.get(DENSE_VECTOR_NAME) if isinstance(vectors, dict) else None
    sparse_vectors = info.config.params.sparse_vectors or {}
    if dense is None or dense.size != expected_dense_dimension:
        raise ValueError("Runbook dense vector schema does not match")
    if SPARSE_VECTOR_NAME not in sparse_vectors:
        raise ValueError("Runbook sparse vector schema is missing")
    if require_payload_indexes and not set(PAYLOAD_INDEXES).issubset(info.payload_schema):
        raise ValueError("Runbook payload index schema is incomplete")
    manifest = read_manifest(client, collection_name, alias)
    if manifest is None:
        raise ValueError("Runbook index manifest is missing")
    if manifest.get("schema_version") != MANIFEST_SCHEMA_VERSION:
        raise ValueError("Runbook index manifest schema does not match")
    if manifest.get("dense_vector_name") != DENSE_VECTOR_NAME:
        raise ValueError("Runbook dense vector manifest does not match")
    if manifest.get("sparse_vector_name") != SPARSE_VECTOR_NAME:
        raise ValueError("Runbook sparse vector manifest does not match")
    if int(manifest.get("dense_dimension", 0)) != expected_dense_dimension:
        raise ValueError("Runbook dense dimension manifest does not match")
    BM25SparseEncoder.from_manifest(dict(manifest.get("sparse_encoder", {})))
    return manifest


class RunbookIndexBuilder:
    def __init__(
        self,
        *,
        client: Any,
        alias: str,
        dense_encoder: DenseEncoder,
        validate_payload_indexes: bool = True,
    ):
        if not re.fullmatch(r"[a-zA-Z0-9_-]+", alias):
            raise ValueError("Runbook alias may contain only letters, digits, underscores, and hyphens")
        self.client = client
        self.alias = alias
        self.dense_encoder = dense_encoder
        self.validate_payload_indexes = validate_payload_indexes

    def build(self, documents: Sequence[RunbookDocument]) -> RunbookBuildResult:
        if not documents:
            raise ValueError("At least one Runbook document is required")
        chunks = chunk_runbooks(documents)
        desired_hash = _content_hash(documents, self.dense_encoder)
        current_target = _alias_target(self.client, self.alias)
        if current_target:
            try:
                current_manifest = validate_runbook_collection(
                    self.client,
                    current_target,
                    self.alias,
                    self.dense_encoder.dimension,
                    require_payload_indexes=self.validate_payload_indexes,
                )
            except Exception:
                current_manifest = None
            if current_manifest and current_manifest.get("content_hash") == desired_hash:
                return RunbookBuildResult(
                    changed=False,
                    collection_name=current_target,
                    manifest_hash=desired_hash,
                    document_count=len(documents),
                    chunk_count=len(chunks),
                )

        collection_name = f"{self.alias}__build_{desired_hash[:12]}"
        if collection_name == current_target:
            collection_name = f"{collection_name}_{uuid4().hex[:8]}"
        elif self.client.collection_exists(collection_name):
            self.client.delete_collection(collection_name)

        sparse_encoder = BM25SparseEncoder.fit([f"{chunk.title}\n{chunk.content}" for chunk in chunks])
        manifest = {
            "schema_version": MANIFEST_SCHEMA_VERSION,
            "content_hash": desired_hash,
            "dense_model": self.dense_encoder.model_name,
            "dense_dimension": self.dense_encoder.dimension,
            "dense_vector_name": DENSE_VECTOR_NAME,
            "sparse_vector_name": SPARSE_VECTOR_NAME,
            "document_count": len(documents),
            "chunk_count": len(chunks),
            "document_versions": sorted({document.version for document in documents}),
            "sparse_encoder": sparse_encoder.to_manifest(),
        }
        self.client.create_collection(
            collection_name=collection_name,
            vectors_config={
                DENSE_VECTOR_NAME: models.VectorParams(
                    size=self.dense_encoder.dimension,
                    distance=models.Distance.COSINE,
                )
            },
            sparse_vectors_config={SPARSE_VECTOR_NAME: models.SparseVectorParams()},
        )
        for field_name, field_schema in PAYLOAD_INDEXES.items():
            self.client.create_payload_index(
                collection_name=collection_name,
                field_name=field_name,
                field_schema=field_schema,
                wait=True,
            )
        texts = [f"{chunk.title}\n{chunk.content}" for chunk in chunks]
        dense_vectors = self.dense_encoder.encode(texts)
        if len(dense_vectors) != len(chunks):
            raise ValueError("Dense encoder result count does not match Runbook chunks")
        points = []
        for chunk, text, dense_vector in zip(chunks, texts, dense_vectors, strict=True):
            if len(dense_vector) != self.dense_encoder.dimension:
                raise ValueError("Dense encoder returned an unexpected vector dimension")
            sparse_vector = sparse_encoder.encode(text)
            points.append(
                models.PointStruct(
                    id=str(uuid5(NAMESPACE_URL, chunk.id)),
                    vector={
                        DENSE_VECTOR_NAME: dense_vector,
                        SPARSE_VECTOR_NAME: models.SparseVector(
                            indices=sparse_vector.indices,
                            values=sparse_vector.values,
                        ),
                    },
                    payload={
                        "kind": chunk.kind,
                        "document_id": chunk.document_id,
                        "chunk_id": chunk.id,
                        "title": chunk.title,
                        "content": chunk.content,
                        "version": chunk.version,
                        "source": chunk.source,
                        "source_path": chunk.source_path,
                        "citation": chunk.citation,
                        "position": chunk.position,
                        "tags": chunk.tags,
                    },
                )
            )
        points.append(
            models.PointStruct(
                id=manifest_point_id(self.alias),
                vector={},
                payload={"kind": MANIFEST_KIND, "manifest": manifest},
            )
        )
        self.client.upsert(collection_name=collection_name, points=points, wait=True)
        validate_runbook_collection(
            self.client,
            collection_name,
            self.alias,
            self.dense_encoder.dimension,
            require_payload_indexes=self.validate_payload_indexes,
        )
        operations: list[Any] = []
        if current_target:
            operations.append(
                models.DeleteAliasOperation(delete_alias=models.DeleteAlias(alias_name=self.alias))
            )
        operations.append(
            models.CreateAliasOperation(
                create_alias=models.CreateAlias(collection_name=collection_name, alias_name=self.alias)
            )
        )
        self.client.update_collection_aliases(change_aliases_operations=operations)
        return RunbookBuildResult(
            changed=True,
            collection_name=collection_name,
            manifest_hash=desired_hash,
            document_count=len(documents),
            chunk_count=len(chunks),
        )


class RunbookIndexReadiness:
    def __init__(
        self,
        *,
        client: Any,
        alias: str,
        expected_dense_dimension: int,
        require_payload_indexes: bool = True,
    ):
        self.client = client
        self.alias = alias
        self.expected_dense_dimension = expected_dense_dimension
        self.require_payload_indexes = require_payload_indexes

    def status(self) -> str:
        try:
            target = _alias_target(self.client, self.alias)
            if not target:
                return "unavailable"
            validate_runbook_collection(
                self.client,
                target,
                self.alias,
                self.expected_dense_dimension,
                require_payload_indexes=self.require_payload_indexes,
            )
        except Exception:
            return "unavailable"
        return "ready"


class QdrantRunbookIndex:
    """Read-only runtime access to an alias prepared by RunbookIndexBuilder."""

    def __init__(self, *, client: Any, alias: str, dense_encoder: DenseEncoder):
        self.client = client
        self.alias = alias
        self.dense_encoder = dense_encoder

    def search(
        self,
        query: str,
        *,
        filters: Mapping[str, str] | None = None,
        limit: int = 3,
    ) -> list[RunbookSearchResult]:
        if not query.strip():
            raise ValueError("Runbook query must not be empty")
        if limit < 1 or limit > 10:
            raise ValueError("Runbook search limit must be between 1 and 10")
        target = _alias_target(self.client, self.alias)
        if not target:
            raise RuntimeError("Offline Runbook index alias is missing")
        manifest = read_manifest(self.client, self.alias, self.alias)
        if manifest is None:
            raise RuntimeError("Offline Runbook index manifest is missing")
        if int(manifest.get("dense_dimension", 0)) != self.dense_encoder.dimension:
            raise RuntimeError("Runtime dense encoder dimension does not match Runbook index")
        sparse_encoder = BM25SparseEncoder.from_manifest(dict(manifest["sparse_encoder"]))
        sparse = sparse_encoder.encode(query)
        dense = self.dense_encoder.encode([query])[0]
        conditions = []
        for key, value in (filters or {}).items():
            payload_key = (
                "kind"
                if key == "doc_type"
                else key if key in {"kind", "document_id", "version"} else f"tags.{key}"
            )
            conditions.append(
                models.FieldCondition(key=payload_key, match=models.MatchValue(value=value))
            )
        candidate_limit = max(limit * 4, 12)
        query_filter = models.Filter(must=conditions)
        if sparse.indices:
            response = self.client.query_points(
                collection_name=self.alias,
                prefetch=[
                    models.Prefetch(
                        query=models.SparseVector(indices=sparse.indices, values=sparse.values),
                        using=SPARSE_VECTOR_NAME,
                        limit=candidate_limit,
                        filter=query_filter,
                    ),
                    models.Prefetch(
                        query=dense,
                        using=DENSE_VECTOR_NAME,
                        limit=candidate_limit,
                        filter=query_filter,
                    ),
                ],
                query=models.RrfQuery(rrf=models.Rrf()),
                limit=limit,
                with_payload=True,
            )
        else:
            response = self.client.query_points(
                collection_name=self.alias,
                query=dense,
                using=DENSE_VECTOR_NAME,
                query_filter=query_filter,
                limit=limit,
                with_payload=True,
            )
        results = []
        for point in response.points:
            payload = dict(point.payload or {})
            results.append(
                RunbookSearchResult(
                    document_id=str(payload["document_id"]),
                    title=str(payload["title"]),
                    content=str(payload["content"]),
                    version=str(payload["version"]),
                    source=str(payload["source"]),
                    citation=str(payload["citation"]),
                    score=float(point.score),
                    tags={str(key): str(value) for key, value in dict(payload.get("tags", {})).items()},
                )
            )
        return results


class BgeM3DenseEncoder:
    model_name: str
    dimension: int

    def __init__(self, *, model_name: str, dimension: int):
        self.model_name = model_name
        self.dimension = dimension
        self._embedder: Any | None = None

    def encode(self, texts: list[str]) -> list[list[float]]:
        if self._embedder is None:
            from app.vector_store import BgeM3Embedder

            self._embedder = BgeM3Embedder(model_name=self.model_name)
        return self._embedder.encode(texts)


def qdrant_client(url: str, *, timeout: float = 5.0) -> QdrantClient:
    return QdrantClient(url=url, timeout=timeout)
