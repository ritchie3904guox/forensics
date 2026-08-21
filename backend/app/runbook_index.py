from __future__ import annotations

from collections import Counter
from dataclasses import dataclass
from hashlib import sha256
import json
from math import log
from pathlib import Path
import re
from typing import Any, Callable, Mapping, Protocol, Sequence
from uuid import NAMESPACE_URL, uuid4, uuid5

import jieba
import yaml
from qdrant_client import QdrantClient, models


DENSE_VECTOR_NAME = "dense"
TITLE_DENSE_VECTOR_NAME = "title_dense"
SPARSE_VECTOR_NAME = "sparse"
MANIFEST_SCHEMA_VERSION = 3
MANIFEST_KIND = "index_manifest"
CHUNKING_SCHEMA_VERSION = 2
DEFAULT_MAX_CHUNK_CHARACTERS = 600
DEFAULT_OVERLAP_CHARACTERS = 90
BM25_TOKENIZER_LEGACY = "jieba_v1"
BM25_TOKENIZER_IDENTIFIERS = "jieba_identifiers_v2"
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
    section_path: tuple[str, ...] = ()
    start_character: int = 0
    end_character: int = 0
    overlap_characters: int = 0

    @property
    def citation(self) -> str:
        return f"{self.source_path}#{self.id}"

    @property
    def embedding_text(self) -> str:
        context = [self.title, *self.section_path, self.content]
        return "\n".join(part for part in context if part).strip()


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
    chunk_id: str = ""
    position: int = 0
    section_path: tuple[str, ...] = ()
    expanded_positions: tuple[int, ...] = ()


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


@dataclass(frozen=True)
class _MarkdownSection:
    path: tuple[str, ...]
    content: str
    start_character: int


def _markdown_sections(document: RunbookDocument) -> list[_MarkdownSection]:
    """Return body sections while keeping Markdown headings as contextual metadata."""

    heading_stack: list[str] = []
    sections: list[_MarkdownSection] = []
    body_lines: list[str] = []
    body_start = 0
    offset = 0

    def flush() -> None:
        nonlocal body_lines, body_start
        content = "\n".join(body_lines).strip()
        if content:
            leading = len("\n".join(body_lines)) - len("\n".join(body_lines).lstrip())
            sections.append(
                _MarkdownSection(
                    path=tuple(heading_stack),
                    content=content,
                    start_character=body_start + leading,
                )
            )
        body_lines = []

    for raw_line in document.content.splitlines(keepends=True):
        line = raw_line.rstrip("\r\n")
        heading = re.match(r"^(#{1,6})\s+(.+?)\s*$", line)
        if heading:
            flush()
            level = len(heading.group(1))
            title = heading.group(2).strip()
            if level == 1 and (not heading_stack or title == document.title):
                heading_stack = []
            else:
                depth = max(level - 2, 0)
                heading_stack = heading_stack[:depth]
                heading_stack.append(title)
        else:
            if not body_lines:
                body_start = offset
            body_lines.append(line)
        offset += len(raw_line)
    flush()
    return sections


def _preferred_split(text: str, start: int, hard_end: int) -> int:
    lower_bound = start + max((hard_end - start) // 2, 1)
    for index in range(hard_end, lower_bound, -1):
        if text[index - 1] in "。！？；.!?;\n":
            return index
    return hard_end


def _overlap_start(text: str, start: int, end: int, overlap_characters: int) -> int:
    target = max(start + 1, end - overlap_characters)
    for index in range(target, end):
        if text[index - 1] in "。！？；.!?;\n":
            return index
    return target


def _split_section(
    section: _MarkdownSection,
    *,
    max_characters: int,
    overlap_characters: int,
) -> list[tuple[str, int, int, int]]:
    text = section.content
    if len(text) <= max_characters:
        start = section.start_character
        return [(text, start, start + len(text), 0)]

    parts: list[tuple[str, int, int, int]] = []
    start = 0
    previous_end = 0
    while start < len(text):
        hard_end = min(start + max_characters, len(text))
        end = len(text) if hard_end == len(text) else _preferred_split(text, start, hard_end)
        content = text[start:end].strip()
        leading = len(text[start:end]) - len(text[start:end].lstrip())
        trailing = len(text[start:end]) - len(text[start:end].rstrip())
        actual_start = start + leading
        actual_end = end - trailing
        overlap = max(previous_end - actual_start, 0)
        if content:
            parts.append(
                (
                    content,
                    section.start_character + actual_start,
                    section.start_character + actual_end,
                    overlap,
                )
            )
        if end >= len(text):
            break
        previous_end = end
        next_start = _overlap_start(text, start, end, overlap_characters)
        start = next_start if next_start > start else end
    return parts


def chunk_runbooks(
    documents: Sequence[RunbookDocument],
    *,
    max_characters: int = DEFAULT_MAX_CHUNK_CHARACTERS,
    overlap_characters: int = DEFAULT_OVERLAP_CHARACTERS,
) -> list[RunbookChunk]:
    """Chunk Markdown by heading-bounded semantic sections with conditional overlap."""

    if max_characters < 100:
        raise ValueError("Runbook max chunk size must be at least 100 characters")
    if overlap_characters < 0 or overlap_characters >= max_characters:
        raise ValueError("Runbook overlap must be non-negative and smaller than max chunk size")
    chunks: list[RunbookChunk] = []
    for document in documents:
        parts = [
            (section, content, start, end, overlap)
            for section in _markdown_sections(document)
            for content, start, end, overlap in _split_section(
                section,
                max_characters=max_characters,
                overlap_characters=overlap_characters,
            )
        ]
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
                section_path=section.path,
                start_character=start,
                end_character=end,
                overlap_characters=overlap,
            )
            for position, (section, content, start, end, overlap) in enumerate(parts, start=1)
        )
    return chunks


def _legacy_bm25_tokens(text: str) -> list[str]:
    return [token.strip().lower() for token in jieba.cut_for_search(text) if token.strip()] or ["__empty__"]


def _bm25_tokens(text: str) -> list[str]:
    """Preserve lexical term frequency while supplementing identifiers Jieba may miss."""

    lexical = _legacy_bm25_tokens(text)
    if lexical == ["__empty__"]:
        lexical = []
    lexical_counts = Counter(lexical)
    identifier_counts = Counter(re.findall(r"[a-zA-Z0-9_./:-]+", text.lower()))
    tokens = list(lexical)
    for token, count in identifier_counts.items():
        tokens.extend([token] * max(count - lexical_counts[token], 0))
    return tokens or ["__empty__"]


def _bm25_tokenizer(name: str) -> Callable[[str], list[str]]:
    if name == BM25_TOKENIZER_LEGACY:
        return _legacy_bm25_tokens
    if name == BM25_TOKENIZER_IDENTIFIERS:
        return _bm25_tokens
    raise ValueError(f"Unsupported BM25 tokenizer: {name}")


class BM25SparseEncoder:
    def __init__(
        self,
        *,
        vocabulary: Mapping[str, int],
        idf: Mapping[str, float],
        average_document_length: float,
        tokenizer_name: str = BM25_TOKENIZER_IDENTIFIERS,
        k1: float = 1.5,
        b: float = 0.75,
    ):
        self.vocabulary = dict(vocabulary)
        self.idf = dict(idf)
        self.average_document_length = average_document_length
        self.tokenizer_name = tokenizer_name
        self.tokenize = _bm25_tokenizer(tokenizer_name)
        self.k1 = k1
        self.b = b

    @classmethod
    def fit(
        cls,
        texts: Sequence[str],
        *,
        tokenizer_name: str = BM25_TOKENIZER_IDENTIFIERS,
        k1: float = 1.5,
        b: float = 0.75,
    ) -> "BM25SparseEncoder":
        tokenizer = _bm25_tokenizer(tokenizer_name)
        tokenized = [tokenizer(text) for text in texts]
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
            tokenizer_name=tokenizer_name,
            k1=k1,
            b=b,
        )

    def encode_document(self, text: str) -> SparseEncoding:
        tokens = self.tokenize(text)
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

    def encode_query(self, text: str) -> SparseEncoding:
        """Encode a BM25 query without applying document length normalization twice."""

        indices = sorted(
            {
                self.vocabulary[token]
                for token in self.tokenize(text)
                if token in self.vocabulary
            }
        )
        return SparseEncoding(indices=indices, values=[1.0] * len(indices))

    def encode(self, text: str) -> SparseEncoding:
        """Backward-compatible alias for document-side BM25 encoding."""

        return self.encode_document(text)

    def to_manifest(self) -> dict[str, Any]:
        return {
            "name": "bm25",
            "document_weighting": "bm25_tf_idf",
            "query_weighting": "binary",
            "tokenizer": self.tokenizer_name,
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
            tokenizer_name=str(manifest.get("tokenizer", BM25_TOKENIZER_LEGACY)),
            k1=float(manifest["k1"]),
            b=float(manifest["b"]),
        )


def manifest_point_id(alias: str) -> str:
    return str(uuid5(NAMESPACE_URL, f"{alias}:runbook-index-manifest"))


def _content_hash(
    documents: Sequence[RunbookDocument],
    dense_encoder: DenseEncoder,
    chunking: Mapping[str, Any],
) -> str:
    payload = {
        "manifest_schema_version": MANIFEST_SCHEMA_VERSION,
        "dense_model": dense_encoder.model_name,
        "dense_dimension": dense_encoder.dimension,
        "chunking": dict(chunking),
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


def _merge_overlapping_texts(parts: Sequence[str]) -> str:
    merged = ""
    for raw_part in parts:
        part = raw_part.strip()
        if not part:
            continue
        if not merged:
            merged = part
            continue
        maximum = min(len(merged), len(part), DEFAULT_OVERLAP_CHARACTERS * 2)
        overlap = next(
            (size for size in range(maximum, 0, -1) if merged.endswith(part[:size])),
            0,
        )
        separator = "" if overlap else "\n\n"
        merged = f"{merged}{separator}{part[overlap:]}"
    return merged


def validate_runbook_collection(
    client: Any,
    collection_name: str,
    alias: str,
    expected_dense_dimension: int,
    *,
    expected_dense_model: str | None = None,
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
    if expected_dense_model and manifest.get("dense_model") != expected_dense_model:
        raise ValueError("Runbook dense model manifest does not match")
    if int(manifest.get("document_count", 0)) < 1 or int(manifest.get("chunk_count", 0)) < 1:
        raise ValueError("Runbook index manifest contains invalid corpus counts")
    title_vector_name = manifest.get("title_dense_vector_name")
    if title_vector_name:
        title_dense = vectors.get(str(title_vector_name)) if isinstance(vectors, dict) else None
        if title_dense is None or title_dense.size != expected_dense_dimension:
            raise ValueError("Runbook title dense vector schema does not match")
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
        chunker: Callable[[Sequence[RunbookDocument]], list[RunbookChunk]] = chunk_runbooks,
        chunking_manifest: Mapping[str, Any] | None = None,
        sparse_tokenizer_name: str = BM25_TOKENIZER_IDENTIFIERS,
    ):
        if not re.fullmatch(r"[a-zA-Z0-9_-]+", alias):
            raise ValueError("Runbook alias may contain only letters, digits, underscores, and hyphens")
        self.client = client
        self.alias = alias
        self.dense_encoder = dense_encoder
        self.validate_payload_indexes = validate_payload_indexes
        self.chunker = chunker
        _bm25_tokenizer(sparse_tokenizer_name)
        self.sparse_tokenizer_name = sparse_tokenizer_name
        self.chunking_manifest = dict(
            chunking_manifest
            or {
                "schema_version": CHUNKING_SCHEMA_VERSION,
                "strategy": "markdown_section_conditional_overlap",
                "max_characters": DEFAULT_MAX_CHUNK_CHARACTERS,
                "overlap_characters": DEFAULT_OVERLAP_CHARACTERS,
                "heading_context": True,
                "context_term_boost": 2.0,
                "separate_title_vector": True,
                "neighbor_expansion_supported": True,
            }
        )

    def build(self, documents: Sequence[RunbookDocument]) -> RunbookBuildResult:
        if not documents:
            raise ValueError("At least one Runbook document is required")
        chunks = self.chunker(documents)
        hash_config = {
            **self.chunking_manifest,
            "sparse_tokenizer": self.sparse_tokenizer_name,
        }
        desired_hash = _content_hash(documents, self.dense_encoder, hash_config)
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

        sparse_encoder = BM25SparseEncoder.fit(
            [chunk.embedding_text for chunk in chunks],
            tokenizer_name=self.sparse_tokenizer_name,
        )
        manifest = {
            "schema_version": MANIFEST_SCHEMA_VERSION,
            "content_hash": desired_hash,
            "dense_model": self.dense_encoder.model_name,
            "dense_dimension": self.dense_encoder.dimension,
            "dense_vector_name": DENSE_VECTOR_NAME,
            "title_dense_vector_name": (
                TITLE_DENSE_VECTOR_NAME if self.chunking_manifest.get("separate_title_vector") else None
            ),
            "sparse_vector_name": SPARSE_VECTOR_NAME,
            "document_count": len(documents),
            "chunk_count": len(chunks),
            "document_versions": sorted({document.version for document in documents}),
            "chunking": self.chunking_manifest,
            "overlap_chunk_count": sum(bool(chunk.overlap_characters) for chunk in chunks),
            "maximum_chunk_characters": max(len(chunk.content) for chunk in chunks),
            "average_chunk_characters": sum(len(chunk.content) for chunk in chunks) / len(chunks),
            "sparse_encoder": sparse_encoder.to_manifest(),
        }
        vectors_config = {
            DENSE_VECTOR_NAME: models.VectorParams(
                size=self.dense_encoder.dimension,
                distance=models.Distance.COSINE,
            )
        }
        if self.chunking_manifest.get("separate_title_vector"):
            vectors_config[TITLE_DENSE_VECTOR_NAME] = models.VectorParams(
                size=self.dense_encoder.dimension,
                distance=models.Distance.COSINE,
            )
        self.client.create_collection(
            collection_name=collection_name,
            vectors_config=vectors_config,
            sparse_vectors_config={SPARSE_VECTOR_NAME: models.SparseVectorParams()},
        )
        for field_name, field_schema in PAYLOAD_INDEXES.items():
            self.client.create_payload_index(
                collection_name=collection_name,
                field_name=field_name,
                field_schema=field_schema,
                wait=True,
            )
        texts = [chunk.embedding_text for chunk in chunks]
        dense_vectors = self.dense_encoder.encode(texts)
        title_dense_vectors = (
            self.dense_encoder.encode([chunk.title for chunk in chunks])
            if self.chunking_manifest.get("separate_title_vector")
            else [None] * len(chunks)
        )
        if len(dense_vectors) != len(chunks):
            raise ValueError("Dense encoder result count does not match Runbook chunks")
        points = []
        for chunk, text, dense_vector, title_dense_vector in zip(
            chunks,
            texts,
            dense_vectors,
            title_dense_vectors,
            strict=True,
        ):
            if len(dense_vector) != self.dense_encoder.dimension:
                raise ValueError("Dense encoder returned an unexpected vector dimension")
            sparse_vector = sparse_encoder.encode_document(text)
            context_boost = float(self.chunking_manifest.get("context_term_boost", 1.0))
            if context_boost > 1.0:
                context_indices = {
                    sparse_encoder.vocabulary[token]
                    for token in sparse_encoder.tokenize("\n".join((chunk.title, *chunk.section_path)))
                    if token in sparse_encoder.vocabulary
                }
                sparse_vector = SparseEncoding(
                    indices=sparse_vector.indices,
                    values=[
                        value * context_boost if index in context_indices else value
                        for index, value in zip(sparse_vector.indices, sparse_vector.values, strict=True)
                    ],
                )
            vectors: dict[str, Any] = {
                DENSE_VECTOR_NAME: dense_vector,
                SPARSE_VECTOR_NAME: models.SparseVector(
                    indices=sparse_vector.indices,
                    values=sparse_vector.values,
                ),
            }
            if title_dense_vector is not None:
                if len(title_dense_vector) != self.dense_encoder.dimension:
                    raise ValueError("Dense encoder returned an unexpected title vector dimension")
                vectors[TITLE_DENSE_VECTOR_NAME] = title_dense_vector
            points.append(
                models.PointStruct(
                    id=str(uuid5(NAMESPACE_URL, chunk.id)),
                    vector=vectors,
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
                        "section_path": list(chunk.section_path),
                        "start_character": chunk.start_character,
                        "end_character": chunk.end_character,
                        "overlap_characters": chunk.overlap_characters,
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
        expected_dense_model: str | None = None,
        require_payload_indexes: bool = True,
    ):
        self.client = client
        self.alias = alias
        self.expected_dense_dimension = expected_dense_dimension
        self.expected_dense_model = expected_dense_model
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
                expected_dense_model=self.expected_dense_model,
                require_payload_indexes=self.require_payload_indexes,
            )
        except Exception:
            return "unavailable"
        return "ready"


_QUERY_TERM_GROUPS: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("telemetry", ("telemetry", "tracking", "instrumentation", "埋点", "上报")),
    ("duplicate dedup replay 重复 去重 重放", ("duplicate", "dedup", "replay", "重复", "重放")),
    ("missing loss delivery 丢失 缺失", ("missing", "loss", "stopped reporting", "丢失", "没上报")),
    ("inventory stock sold out 库存 缺货", ("inventory", "stock", "sold out", "库存", "缺货")),
    ("allocation sample ratio mismatch SRM 分流 样本比例", ("allocation", "sample ratio", "srm", "分流")),
    ("channel attribution acquisition 渠道 归因", ("channel", "attribution", "acquisition", "渠道", "归因")),
    ("payment checkout gateway 支付 收银台 网关", ("payment", "checkout", "gateway", "支付", "收银台")),
    ("feature flag exposure bucket 曝光 分桶", ("feature flag", "exposure", "bucket", "曝光", "分桶")),
)


def _runbook_query_variants(query: str, *, enabled: bool) -> tuple[tuple[str, float], ...]:
    if not enabled:
        return ((query, 1.0),)
    lowered = query.lower()
    additions = [
        expansion
        for expansion, triggers in _QUERY_TERM_GROUPS
        if any(trigger in lowered for trigger in triggers)
    ]
    normalized = f"{query} {' '.join(additions)}".strip()
    return ((query, 1.0),) if normalized == query else ((query, 1.0), (normalized, 0.45))


class QdrantRunbookIndex:
    """Read-only runtime access to an alias prepared by RunbookIndexBuilder."""

    def __init__(
        self,
        *,
        client: Any,
        alias: str,
        dense_encoder: DenseEncoder,
        reranker: Callable[[str, list[str]], list[float]] | None = None,
        document_level_fusion: bool = True,
        expand_query_terms: bool = False,
        candidate_multiplier: int = 8,
        standard_bm25_query: bool = True,
        retrieval_channels: frozenset[str] | None = None,
        rerank_top_k: int = 3,
        rerank_min_margin: float = 0.15,
        reranker_fail_open: bool = True,
    ):
        if candidate_multiplier < 4:
            raise ValueError("Runbook candidate multiplier must be at least 4")
        self.client = client
        self.alias = alias
        self.dense_encoder = dense_encoder
        self.reranker = reranker
        self.document_level_fusion = document_level_fusion
        self.expand_query_terms = expand_query_terms
        self.candidate_multiplier = candidate_multiplier
        self.standard_bm25_query = standard_bm25_query
        self.rerank_top_k = max(1, rerank_top_k)
        self.rerank_min_margin = rerank_min_margin
        self.reranker_fail_open = reranker_fail_open
        self.retrieval_channels = retrieval_channels or frozenset(
            {SPARSE_VECTOR_NAME, DENSE_VECTOR_NAME, TITLE_DENSE_VECTOR_NAME}
        )
        if not self.retrieval_channels or not self.retrieval_channels.issubset(
            {SPARSE_VECTOR_NAME, DENSE_VECTOR_NAME, TITLE_DENSE_VECTOR_NAME}
        ):
            raise ValueError("Runbook retrieval channels are invalid")

    def search(
        self,
        query: str,
        *,
        filters: Mapping[str, str] | None = None,
        limit: int = 3,
        expand_neighbors: bool = True,
        neighbor_window: int = 1,
        deduplicate_documents: bool = True,
    ) -> list[RunbookSearchResult]:
        if not query.strip():
            raise ValueError("Runbook query must not be empty")
        if limit < 1 or limit > 10:
            raise ValueError("Runbook search limit must be between 1 and 10")
        if neighbor_window < 0 or neighbor_window > 2:
            raise ValueError("Runbook neighbor window must be between 0 and 2")
        target = _alias_target(self.client, self.alias)
        if not target:
            raise RuntimeError("Offline Runbook index alias is missing")
        manifest = read_manifest(self.client, target, self.alias)
        if manifest is None:
            raise RuntimeError("Offline Runbook index manifest is missing")
        if int(manifest.get("dense_dimension", 0)) != self.dense_encoder.dimension:
            raise RuntimeError("Runtime dense encoder dimension does not match Runbook index")
        if manifest.get("dense_model") != self.dense_encoder.model_name:
            raise RuntimeError("Runtime dense encoder model does not match Runbook index")
        sparse_encoder = BM25SparseEncoder.from_manifest(dict(manifest["sparse_encoder"]))
        conditions = self._payload_conditions(filters)
        ranked = (
            self._document_hybrid_search(
                target,
                manifest,
                query,
                conditions,
                sparse_encoder,
                limit,
            )
            if deduplicate_documents and self.document_level_fusion
            else self._legacy_point_fusion_search(
                target,
                manifest,
                query,
                conditions,
                sparse_encoder,
                limit,
                deduplicate_documents,
            )
        )
        payloads = [dict(point.payload or {}) for point, _ in ranked]
        expanded = self._expand_payloads(target, payloads, neighbor_window) if expand_neighbors else payloads
        return [
            RunbookSearchResult(
                document_id=str(payload["document_id"]),
                title=str(payload["title"]),
                content=str(payload["content"]),
                version=str(payload["version"]),
                source=str(payload["source"]),
                citation=str(payload["citation"]),
                score=float(score),
                tags={str(key): str(value) for key, value in dict(payload.get("tags", {})).items()},
                chunk_id=str(payload.get("chunk_id", "")),
                position=int(payload.get("position", 0)),
                section_path=tuple(str(item) for item in payload.get("section_path", [])),
                expanded_positions=tuple(int(item) for item in payload.get("expanded_positions", [])),
            )
            for (point, score), payload in zip(ranked, expanded, strict=True)
        ]

    @staticmethod
    def _payload_conditions(filters: Mapping[str, str] | None) -> list[Any]:
        conditions = []
        for key, value in (filters or {}).items():
            payload_key = (
                "kind"
                if key == "doc_type"
                else key if key in {"kind", "document_id", "version"} else f"tags.{key}"
            )
            conditions.append(models.FieldCondition(key=payload_key, match=models.MatchValue(value=value)))
        return conditions

    def _document_hybrid_search(
        self,
        target: str,
        manifest: Mapping[str, Any],
        query: str,
        conditions: Sequence[Any],
        sparse_encoder: BM25SparseEncoder,
        limit: int,
    ) -> list[tuple[Any, float]]:
        candidate_documents = max(limit * 4, 16)
        fused: dict[str, tuple[Any, float]] = {}
        for variant, query_weight in _runbook_query_variants(query, enabled=self.expand_query_terms):
            ranked = self._legacy_point_fusion_search(
                target,
                manifest,
                variant,
                conditions,
                sparse_encoder,
                candidate_documents,
                True,
            )
            for rank, (point, _) in enumerate(ranked, start=1):
                document_id = str(dict(point.payload or {}).get("document_id", ""))
                if not document_id:
                    continue
                existing = fused.get(document_id)
                score = query_weight / (60.0 + rank)
                fused[document_id] = (
                    existing[0] if existing else point,
                    (existing[1] if existing else 0.0) + score,
                )
        candidates = sorted(fused.values(), key=lambda item: item[1], reverse=True)
        if not self.reranker or not candidates:
            return candidates[:limit]
        rerank_window = min(self.rerank_top_k, len(candidates))
        head = candidates[:rerank_window]
        passages = []
        for point, _ in head:
            payload = dict(point.payload or {})
            section = " > ".join(str(value) for value in payload.get("section_path", []))
            passages.append(
                f"{payload.get('title', '')}\n{section}\n{payload.get('content', '')}".strip()
            )
        try:
            rerank_scores = self.reranker(query, passages)
        except Exception:
            if self.reranker_fail_open:
                return candidates[:limit]
            raise
        if len(rerank_scores) != len(head):
            if self.reranker_fail_open:
                return candidates[:limit]
            raise ValueError("Runbook reranker result count does not match candidates")
        best_index = max(range(len(head)), key=lambda index: rerank_scores[index])
        if (
            best_index == 0
            or rerank_scores[best_index] - rerank_scores[0] < self.rerank_min_margin
        ):
            return candidates[:limit]
        reranked_head = [
            (point, float(score))
            for (point, _), score in zip(head, rerank_scores, strict=True)
        ]
        reranked_head.sort(key=lambda item: item[1], reverse=True)
        return [*reranked_head, *candidates[rerank_window:limit]][:limit]

    def _legacy_point_fusion_search(
        self,
        target: str,
        manifest: Mapping[str, Any],
        query: str,
        conditions: Sequence[Any],
        sparse_encoder: BM25SparseEncoder,
        limit: int,
        deduplicate_documents: bool,
    ) -> list[tuple[Any, float]]:
        sparse = (
            sparse_encoder.encode_query(query)
            if self.standard_bm25_query
            else sparse_encoder.encode_document(query)
        )
        dense = self.dense_encoder.encode([query])[0]
        candidate_limit = max(limit * 4, 12)
        query_filter = models.Filter(must=list(conditions))
        prefetch = []
        if sparse.indices and SPARSE_VECTOR_NAME in self.retrieval_channels:
            prefetch.append(
                models.Prefetch(
                    query=models.SparseVector(indices=sparse.indices, values=sparse.values),
                    using=SPARSE_VECTOR_NAME,
                    limit=candidate_limit,
                    filter=query_filter,
                )
            )
        if DENSE_VECTOR_NAME in self.retrieval_channels:
            prefetch.append(
                models.Prefetch(
                    query=dense,
                    using=DENSE_VECTOR_NAME,
                    limit=candidate_limit,
                    filter=query_filter,
                )
            )
        if (
            TITLE_DENSE_VECTOR_NAME in self.retrieval_channels
            and manifest.get("title_dense_vector_name") == TITLE_DENSE_VECTOR_NAME
        ):
            prefetch.append(
                models.Prefetch(
                    query=dense,
                    using=TITLE_DENSE_VECTOR_NAME,
                    limit=candidate_limit,
                    filter=query_filter,
                )
            )
        if not prefetch:
            return []
        if len(prefetch) > 1:
            response = self.client.query_points(
                collection_name=target,
                prefetch=prefetch,
                query=models.RrfQuery(rrf=models.Rrf()),
                limit=candidate_limit if deduplicate_documents else limit,
                with_payload=True,
            )
        else:
            only = prefetch[0]
            response = self.client.query_points(
                collection_name=target,
                query=only.query,
                using=only.using,
                query_filter=query_filter,
                limit=candidate_limit if deduplicate_documents else limit,
                with_payload=True,
            )
        if not deduplicate_documents:
            return [(point, float(point.score)) for point in response.points[:limit]]

        grouped: dict[str, list[Any]] = {}
        document_scores: dict[str, float] = {}
        for point in response.points:
            document_id = str(dict(point.payload or {}).get("document_id", ""))
            grouped.setdefault(document_id, []).append(point)
            document_scores.setdefault(document_id, float(point.score))

        query_tokens = set(sparse_encoder.tokenize(query))

        def chunk_relevance(point: Any) -> tuple[float, float]:
            payload = dict(point.payload or {})
            section_text = " ".join(str(value) for value in payload.get("section_path", []))
            chunk_tokens = set(
                sparse_encoder.tokenize(f"{section_text}\n{payload.get('content', '')}")
            )
            lexical_score = sum(
                sparse_encoder.idf.get(token, 0.0)
                for token in query_tokens.intersection(chunk_tokens)
            )
            return lexical_score, float(point.score)

        selected = []
        for document_id, points in grouped.items():
            selected.append((max(points, key=chunk_relevance), document_scores[document_id]))
            if len(selected) >= limit:
                break
        return selected

    def _expand_payloads(
        self,
        collection_name: str,
        payloads: Sequence[dict[str, Any]],
        neighbor_window: int,
    ) -> list[dict[str, Any]]:
        if neighbor_window == 0 or not payloads:
            return [dict(payload) for payload in payloads]

        requested_ids: set[str] = set()
        for payload in payloads:
            document_id = str(payload.get("document_id", ""))
            position = int(payload.get("position", 0))
            for adjacent in range(max(position - neighbor_window, 1), position + neighbor_window + 1):
                requested_ids.add(str(uuid5(NAMESPACE_URL, f"{document_id}#chunk-{adjacent}")))
        records = self.client.retrieve(
            collection_name=collection_name,
            ids=sorted(requested_ids),
            with_payload=True,
            with_vectors=False,
        )
        by_document_position = {
            (str(record.payload.get("document_id", "")), int(record.payload.get("position", 0))): dict(record.payload)
            for record in records
            if record.payload
        }

        expanded: list[dict[str, Any]] = []
        for payload in payloads:
            item = dict(payload)
            document_id = str(item.get("document_id", ""))
            position = int(item.get("position", 0))
            section_path = tuple(str(value) for value in item.get("section_path", []))
            neighbors = []
            for adjacent in range(max(position - neighbor_window, 1), position + neighbor_window + 1):
                candidate = by_document_position.get((document_id, adjacent))
                if candidate is None:
                    continue
                candidate_section = tuple(str(value) for value in candidate.get("section_path", []))
                if candidate_section != section_path:
                    continue
                neighbors.append(candidate)
            neighbors.sort(key=lambda value: int(value.get("position", 0)))
            if neighbors:
                positions = [int(value["position"]) for value in neighbors]
                item["content"] = _merge_overlapping_texts(
                    [str(value.get("content", "")) for value in neighbors]
                )
                item["expanded_positions"] = positions
                item["citation"] = (
                    f"{item['source_path']}#chunk-{positions[0]}"
                    if len(positions) == 1
                    else f"{item['source_path']}#chunk-{positions[0]}..chunk-{positions[-1]}"
                )
            expanded.append(item)
        return expanded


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


class BgeRunbookReranker:
    """Lazy adapter so API startup does not load reranker weights before first retrieval."""

    def __init__(
        self,
        *,
        model_name: str | None = None,
        model_dir: Path | None = None,
        device: str | None = None,
        batch_size: int | None = None,
        max_length: int | None = None,
    ) -> None:
        self.model_name = model_name
        self.model_dir = model_dir
        self.device = device
        self.batch_size = batch_size
        self.max_length = max_length
        self._reranker: Any | None = None

    def __call__(self, query: str, passages: list[str]) -> list[float]:
        if self._reranker is None:
            from app.vector_store import BgeReranker

            self._reranker = BgeReranker(
                model_name=self.model_name,
                model_dir=self.model_dir,
                device=self.device,
                batch_size=self.batch_size,
                max_length=self.max_length,
            )
        return self._reranker.score(query, passages)


def qdrant_client(url: str, *, timeout: float = 5.0) -> QdrantClient:
    return QdrantClient(url=url, timeout=timeout)
