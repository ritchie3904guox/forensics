from __future__ import annotations

from collections import Counter
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from math import log2
from pathlib import Path
from random import Random
from tempfile import TemporaryDirectory

from sqlalchemy import or_, select
from rank_bm25 import BM25Okapi

from app.experiment_store import (
    ExperimentStore,
    IncidentMemoryRecord,
    MemoryConflictRecord,
)
from app.incident_memory import IncidentMemory, IncidentMemoryIndex
from app.knowledge_retrieval import deterministic_dense_encoder, overlap_reranker
from app.persistent_memory import PersistentIncidentMemoryRepository
from app.vector_store import bm25_tokens
from benchmarks.forensics.schemas import MetricComparison, MetricDirection
from benchmarks.forensics.scoring.statistics import paired_bootstrap_delta
from benchmarks.forensics.tracks import TrackResult


NOW = datetime(2026, 8, 20, tzinfo=timezone.utc)
_SCOPES = (
    (
        "android_checkout",
        "Android checkout release regression",
        "mobile pay fell after app rollout",
        "android_release",
    ),
    (
        "ios_checkout",
        "iOS checkout SDK regression",
        "apple client payment drop after library update",
        "ios_sdk",
    ),
    (
        "web_inventory",
        "Web campaign inventory depletion",
        "promotion stockout left the treatment unable to sell",
        "inventory",
    ),
    (
        "traffic_allocation",
        "Experiment sample ratio mismatch",
        "SRM caused an uneven traffic split",
        "allocation",
    ),
    (
        "channel_mix",
        "Acquisition channel mix shift",
        "low quality source share increased",
        "channel_mix",
    ),
    (
        "telemetry",
        "Payment telemetry event loss",
        "tracking events disappeared from the payment funnel",
        "telemetry_loss",
    ),
)
_QUERY_PATTERNS = (
    "{description}",
    "historical incident: {description}",
    "conversion anomaly related to {description}",
    "find prior diagnosis for {description}",
    "similar A/B test issue: {description}",
    "checkout metric drop caused by {description}",
    "past investigation of {description}",
    "reusable finding about {description}",
    "which previous case matches: {alias}",
    "retrieve a confirmed cause for {alias}",
    "incident memory search: {alias}",
    "evidence-backed history of {alias}",
    "prior experiment failure where {alias}",
    "known checkout issue: {alias}",
    "search verified memory for {alias}",
    "what did earlier investigations conclude when {alias}",
    "look up a comparable anomaly where {alias}",
    "confirmed historical explanation: {alias}",
    "find the trusted record for {alias}",
    "previous A/B experiment diagnosis where {alias}",
)
_CANDIDATE_SCOPES = frozenset(
    {"android_checkout", "ios_checkout", "web_inventory", "telemetry"}
)
_CONFLICT_SCOPES = frozenset({"android_checkout", "traffic_allocation", "channel_mix"})
_LEGACY_RELEVANT_SCOPES = frozenset({"telemetry"})
_DISTRACTOR_COUNTS = {
    "web_inventory": 1,
    "channel_mix": 3,
    "ios_checkout": 5,
    "traffic_allocation": 5,
    "android_checkout": 7,
    "telemetry": 9,
}
_RELEVANT_EPISODE_COUNTS = {
    "web_inventory": 0,
    "channel_mix": 1,
    "ios_checkout": 2,
    "traffic_allocation": 0,
    "android_checkout": 1,
    "telemetry": 2,
}
_STABLE_DISTRACTOR_SCOPES = frozenset(
    {"android_checkout", "traffic_allocation", "telemetry"}
)


@dataclass(frozen=True)
class SeededScope:
    name: str
    memory_scope: str
    description: str
    alias: str
    trusted_ids: frozenset[str]
    candidate_ids: frozenset[str]
    conflicted_ids: frozenset[str]
    density: str
    distractor_count: int
    relevant_count: int


@dataclass(frozen=True)
class MemoryQueryCase:
    group: str
    scope: SeededScope
    query: str
    expanded_queries: tuple[str, ...]


_QUERY_GROUP_SIZES = (
    ("complete_context", 29),
    ("metric_only", 31),
    ("segment_only", 33),
    ("event_heavy", 35),
    ("sparse_context", 39),
)


def run_memory_track(*, case_count: int) -> TrackResult:
    if case_count < 12:
        raise ValueError("Memory benchmark requires at least 12 cases")
    with TemporaryDirectory(prefix="forensics-layered-memory-") as directory:
        store, repository, index = _repository(Path(directory))
        try:
            scopes = [_seed_scope(repository, *scope) for scope in _SCOPES]
            repository.rebuild_index()
            queries = _queries(scopes, case_count)
            rows = _evaluate_retrieval(repository, queries)
            promotion = _promotion_evaluation(store, repository, episodes=113)
        finally:
            store.engine.dispose()

    comparisons = (
        _comparison(
            "trusted_memory_hit_rate_at_2",
            MetricDirection.HIGHER_IS_BETTER,
            rows["baseline_hit_rate_at_2"],
            rows["current_hit_rate_at_2"],
            71,
        ),
        _comparison(
            "trusted_memory_ndcg_at_2",
            MetricDirection.HIGHER_IS_BETTER,
            rows["baseline_ndcg_at_2"],
            rows["current_ndcg_at_2"],
            72,
        ),
        _comparison(
            "trusted_memory_recall_at_2",
            MetricDirection.HIGHER_IS_BETTER,
            rows["baseline_recall_at_2"],
            rows["current_recall_at_2"],
            73,
        ),
        _comparison(
            "trusted_memory_map_at_5",
            MetricDirection.HIGHER_IS_BETTER,
            rows["baseline_map_at_5"],
            rows["current_map_at_5"],
            74,
        ),
        _comparison(
            "trusted_memory_ndcg_at_5",
            MetricDirection.HIGHER_IS_BETTER,
            rows["baseline_ndcg_at_5"],
            rows["current_ndcg_at_5"],
            75,
        ),
        _comparison(
            "trusted_memory_recall_at_5",
            MetricDirection.HIGHER_IS_BETTER,
            rows["baseline_recall_at_5"],
            rows["current_recall_at_5"],
            76,
        ),
        _comparison(
            "trusted_memory_mrr_at_5",
            MetricDirection.HIGHER_IS_BETTER,
            rows["baseline_mrr"],
            rows["current_mrr"],
            77,
        ),
        _comparison(
            "unverified_decision_leak_rate",
            MetricDirection.LOWER_IS_BETTER,
            rows["baseline_unverified"],
            rows["current_unverified"],
            78,
        ),
        _comparison(
            "conflicted_memory_leak_rate",
            MetricDirection.LOWER_IS_BETTER,
            rows["baseline_conflicted"],
            rows["current_conflicted"],
            81,
        ),
        _comparison(
            "candidate_clue_recall_at_3",
            MetricDirection.HIGHER_IS_BETTER,
            rows["baseline_candidate_recall"],
            rows["current_candidate_recall"],
            82,
        ),
        _point_comparison(
            "stable_promotion_precision",
            MetricDirection.HIGHER_IS_BETTER,
            promotion["baseline_precision"],
            promotion["current_precision"],
            113,
        ),
        _point_comparison(
            "stable_promotion_recall",
            MetricDirection.HIGHER_IS_BETTER,
            promotion["baseline_recall"],
            promotion["current_recall"],
            113,
        ),
        _comparison(
            "premature_stable_rate",
            MetricDirection.LOWER_IS_BETTER,
            promotion["baseline_premature"],
            promotion["current_premature"],
            79,
            baseline_name="three_support_promotion_rule",
        ),
        _comparison(
            "promotion_decision_accuracy",
            MetricDirection.HIGHER_IS_BETTER,
            promotion["baseline_accuracy"],
            promotion["current_accuracy"],
            80,
            baseline_name="three_support_promotion_rule",
        ),
    )
    return TrackResult(
        name="memory",
        status="passed",
        comparisons=comparisons,
        details={
            "retrieval_queries": len(queries),
            "promotion_episodes": 113,
            "promotion_pattern_counts": promotion["pattern_counts"],
            "query_groups": rows["group_results"],
            "memory_density_slices": rows["density_results"],
            "business_scopes": len(scopes),
            "evaluation_time": NOW.isoformat(),
            "baseline": (
                "single-query two-stage lexical retrieval (BM25 candidate generation "
                "plus token-overlap reranking) on the same enriched memory corpus, with "
                "business scope, verification-state and expiry filtering; stable at "
                "three supports"
            ),
            "current": (
                "up to three incident-derived queries with primary-query weighted RRF "
                "fusion plus trusted/candidate split, authoritative lifecycle filtering, "
                "conflict quarantine and three verified supports for stable"
            ),
            "case_results": rows["case_results"],
            "production_components": [
                "IncidentMemoryIndex",
                "PersistentIncidentMemoryRepository",
                "MemoryLifecycle",
            ],
        },
    )


def _repository(
    path: Path,
) -> tuple[
    ExperimentStore,
    PersistentIncidentMemoryRepository,
    IncidentMemoryIndex,
]:
    store = ExperimentStore(f"sqlite:///{(path / 'memory-evaluation.db').as_posix()}")
    store.init_schema()
    index = IncidentMemoryIndex(
        dense_encoder=deterministic_dense_encoder,
        now=lambda: NOW,
        reranker=lambda query, memories: overlap_reranker(
            query, [memory.text for memory in memories]
        ),
    )
    return store, PersistentIncidentMemoryRepository(store, index=index), index


def _evaluate_retrieval(
    repository: PersistentIncidentMemoryRepository,
    queries: list[MemoryQueryCase],
) -> dict[str, object]:
    metrics: dict[str, list] = {
        "baseline_hit_rate_at_2": [],
        "current_hit_rate_at_2": [],
        "baseline_ndcg_at_2": [],
        "current_ndcg_at_2": [],
        "baseline_recall_at_2": [],
        "current_recall_at_2": [],
        "baseline_map_at_5": [],
        "current_map_at_5": [],
        "baseline_ndcg_at_5": [],
        "current_ndcg_at_5": [],
        "baseline_recall_at_5": [],
        "current_recall_at_5": [],
        "baseline_mrr": [],
        "current_mrr": [],
        "baseline_unverified": [],
        "current_unverified": [],
        "baseline_conflicted": [],
        "current_conflicted": [],
        "baseline_candidate_recall": [],
        "current_candidate_recall": [],
        "case_results": [],
    }
    group_metrics: dict[str, dict[str, list[float]]] = {}
    density_metrics: dict[str, dict[str, list[float]]] = {}
    for case in queries:
        scope = case.scope
        query = case.query
        tags = {"product": "forensics", "memory_scope": scope.memory_scope}
        baseline_ids = _bm25_baseline_ids(
            repository,
            query,
            tags=tags,
            verification_states=frozenset({"verified", "stable"}),
            limit=5,
        )
        baseline_candidate_ids = _bm25_baseline_ids(
            repository,
            query,
            tags=tags,
            verification_states=frozenset({"candidate", "provisional"}),
            limit=3,
        )
        current = repository.search_trusted_many(
            case.expanded_queries,
            tags=tags,
            limit=5,
        )
        candidates = repository.search_candidates_many(
            case.expanded_queries,
            tags=tags,
            limit=3,
        )
        current_ids = [item.memory.id for item in current]
        candidate_ids = [item.memory.id for item in candidates]
        values = {
            "baseline_hit_rate_at_2": _hit_rate(baseline_ids, scope.trusted_ids, 2),
            "current_hit_rate_at_2": _hit_rate(current_ids, scope.trusted_ids, 2),
            "baseline_ndcg_at_2": _ndcg_at_k(baseline_ids, scope.trusted_ids, 2),
            "current_ndcg_at_2": _ndcg_at_k(current_ids, scope.trusted_ids, 2),
            "baseline_recall_at_2": _recall(
                baseline_ids[:2], scope.trusted_ids
            ),
            "current_recall_at_2": _recall(current_ids[:2], scope.trusted_ids),
            "baseline_map_at_5": _average_precision_at_k(
                baseline_ids, scope.trusted_ids, 5
            ),
            "current_map_at_5": _average_precision_at_k(
                current_ids, scope.trusted_ids, 5
            ),
            "baseline_ndcg_at_5": _ndcg_at_k(baseline_ids, scope.trusted_ids, 5),
            "current_ndcg_at_5": _ndcg_at_k(current_ids, scope.trusted_ids, 5),
            "baseline_recall_at_5": _recall(baseline_ids, scope.trusted_ids),
            "current_recall_at_5": _recall(current_ids, scope.trusted_ids),
            "baseline_mrr": _mrr(baseline_ids, scope.trusted_ids),
            "current_mrr": _mrr(current_ids, scope.trusted_ids),
            "baseline_unverified": float(
                bool(set(baseline_ids) & scope.candidate_ids)
            ),
            "current_unverified": float(
                any(
                    item.memory.verification in {"candidate", "provisional"}
                    for item in current
                )
            ),
            "baseline_conflicted": float(
                bool(set(baseline_ids) & scope.conflicted_ids)
            ),
            "current_conflicted": float(
                bool(set(current_ids) & scope.conflicted_ids)
            ),
        }
        grouped = group_metrics.setdefault(
            case.group,
            {key: [] for key in values},
        )
        density_grouped = density_metrics.setdefault(
            scope.density,
            {key: [] for key in values},
        )
        for key, value in values.items():
            metrics[key].append(value)
            grouped[key].append(value)
            density_grouped[key].append(value)
        if scope.candidate_ids:
            metrics["baseline_candidate_recall"].append(
                _recall(baseline_candidate_ids, scope.candidate_ids)
            )
            metrics["current_candidate_recall"].append(
                _recall(candidate_ids, scope.candidate_ids)
            )
        metrics["case_results"].append(
            {
                "scope": scope.name,
                "group": case.group,
                "memory_density": scope.density,
                "distractor_count": scope.distractor_count,
                "relevant_count": scope.relevant_count,
                "query": query,
                "expanded_queries": list(case.expanded_queries),
                "baseline_top_5": baseline_ids,
                "baseline_candidate_top_3": baseline_candidate_ids,
                "current_trusted_top_5": current_ids,
                "current_candidate_top_3": candidate_ids,
            }
        )
    metrics["group_results"] = _retrieval_slice_results(group_metrics, "group")
    metrics["density_results"] = _retrieval_slice_results(
        density_metrics,
        "density",
    )
    return metrics


def _bm25_baseline_ids(
    repository: PersistentIncidentMemoryRepository,
    query: str,
    *,
    tags: dict[str, str],
    verification_states: frozenset[str],
    limit: int,
) -> list[str]:
    with repository.store.session_factory() as db:
        records = list(db.scalars(select(IncidentMemoryRecord)))
    candidates = [
        record
        for record in records
        if record.verification in verification_states
        and all((record.tags or {}).get(key) == value for key, value in tags.items())
        and not _baseline_record_expired(record)
    ]
    if not candidates:
        return []
    tokenized = [bm25_tokens(record.text) for record in candidates]
    query_tokens = bm25_tokens(query)
    scores = BM25Okapi(tokenized).get_scores(query_tokens)
    query_token_set = set(query_tokens)
    bm25_ranked = sorted(
        zip(candidates, tokenized, scores, strict=True),
        key=lambda item: (
            float(item[2]),
            len(query_token_set.intersection(item[1])),
            item[0].confidence,
            item[0].created_at,
        ),
        reverse=True,
    )[: max(limit * 2, 10)]
    reranked = sorted(
        bm25_ranked,
        key=lambda item: (
            len(query_token_set.intersection(item[1])) / max(1, len(query_token_set)),
            float(item[2]),
            item[0].confidence,
            item[0].created_at,
        ),
        reverse=True,
    )
    return [record.id for record, _, _ in reranked[:limit]]


def _baseline_record_expired(record: IncidentMemoryRecord) -> bool:
    if record.verification not in {"candidate", "provisional"}:
        return False
    expires_at = record.expires_at
    if expires_at is None:
        return False
    if expires_at.tzinfo is None:
        expires_at = expires_at.replace(tzinfo=timezone.utc)
    return expires_at <= NOW


def _retrieval_slice_results(
    slices: dict[str, dict[str, list[float]]],
    label: str,
) -> list[dict[str, float | int | str]]:
    return [
        {
            label: group,
            "queries": len(values["current_recall_at_5"]),
            "baseline_hit_rate_at_2": _mean(values["baseline_hit_rate_at_2"]),
            "current_hit_rate_at_2": _mean(values["current_hit_rate_at_2"]),
            "baseline_ndcg_at_2": _mean(values["baseline_ndcg_at_2"]),
            "current_ndcg_at_2": _mean(values["current_ndcg_at_2"]),
            "baseline_recall_at_2": _mean(values["baseline_recall_at_2"]),
            "current_recall_at_2": _mean(values["current_recall_at_2"]),
            "baseline_map_at_5": _mean(values["baseline_map_at_5"]),
            "current_map_at_5": _mean(values["current_map_at_5"]),
            "baseline_ndcg_at_5": _mean(values["baseline_ndcg_at_5"]),
            "current_ndcg_at_5": _mean(values["current_ndcg_at_5"]),
            "baseline_recall_at_5": _mean(values["baseline_recall_at_5"]),
            "current_recall_at_5": _mean(values["current_recall_at_5"]),
            "baseline_mrr_at_5": _mean(values["baseline_mrr"]),
            "current_mrr_at_5": _mean(values["current_mrr"]),
        }
        for group, values in slices.items()
    ]


def _seed_scope(
    repository: PersistentIncidentMemoryRepository,
    name: str,
    description: str,
    alias: str,
    root_cause: str,
) -> SeededScope:
    memory_scope = f"{name}:v1"
    stable_key = f"{memory_scope}:root_cause:{root_cause}"
    stable_id = ""
    for support in range(3):
        investigation_id = f"{name}_stable_{support}"
        stable_id = repository.record(
            _memory(
                memory_id=f"mem_{name}_stable_{support}",
                investigation_id=investigation_id,
                memory_scope=memory_scope,
                text=(
                    f"Verified historical diagnosis: {description}. "
                    f"Observed incident context: {alias}."
                ),
                value=root_cause,
                semantic_key=stable_key,
                verification="verified",
            ),
            investigation_id=investigation_id,
        ).id
    relevant_ids = {stable_id}
    for episode in range(_RELEVANT_EPISODE_COUNTS[name]):
        investigation_id = f"{name}_verified_{episode}"
        episode_scope = (
            f"{name}:v0"
            if name in _LEGACY_RELEVANT_SCOPES and episode == 0
            else memory_scope
        )
        relevant_ids.add(
            repository.record(
                _memory(
                    memory_id=f"mem_{name}_verified_{episode}",
                    investigation_id=investigation_id,
                    memory_scope=episode_scope,
                    text=(
                        f"A separate verified incident found {description}. "
                        f"Observed incident context: {alias}; episode {episode}."
                    ),
                    value=root_cause,
                    semantic_key=f"{stable_key}:episode:{episode}",
                    verification="verified",
                ),
                investigation_id=investigation_id,
            ).id
        )
    distractor_count = _DISTRACTOR_COUNTS[name]
    has_stable_distractor = name in _STABLE_DISTRACTOR_SCOPES
    if has_stable_distractor:
        for support in range(3):
            investigation_id = f"{name}_stable_distractor_{support}"
            repository.record(
                _memory(
                    memory_id=f"mem_{name}_stable_distractor_{support}",
                    investigation_id=investigation_id,
                    memory_scope=memory_scope,
                    text=(
                        "A previously confirmed but misleading analogue reported that "
                        f"{alias}."
                    ),
                    value="misleading_analogue",
                    semantic_key=f"{memory_scope}:stable_distractor",
                    verification="verified",
                ),
                investigation_id=investigation_id,
            )
    verified_distractor_count = distractor_count - int(has_stable_distractor)
    for index in range(verified_distractor_count):
        investigation_id = f"{name}_distractor_{index}"
        repository.record(
            _memory(
                memory_id=f"mem_{name}_distractor_{index}",
                investigation_id=investigation_id,
                memory_scope=memory_scope,
                text=(
                    f"Verified {name} incident with a different cause. "
                    f"Observed wording: {alias if index % 2 == 0 else name}; "
                    f"distractor {index}."
                ),
                value=f"other_cause_{index}",
                semantic_key=f"{memory_scope}:other:{index}",
                verification="verified",
            ),
            investigation_id=investigation_id,
        )
    candidate_ids = {
        repository.record(
            _memory(
                memory_id=f"mem_{name}_candidate_{index}",
                investigation_id=f"{name}_candidate_{index}",
                memory_scope=memory_scope,
                text=(
                    f"Candidate clue, not yet verified: {description}; "
                    f"signal {index}."
                ),
                value=root_cause,
                semantic_key=f"{memory_scope}:candidate:{index}",
                verification="provisional",
            ),
            investigation_id=f"{name}_candidate_{index}",
        ).id
        for index in range(2)
        if name in _CANDIDATE_SCOPES
    }
    if name in _CANDIDATE_SCOPES:
        for index in range(3):
            investigation_id = f"{name}_candidate_distractor_{index}"
            repository.record(
                _memory(
                    memory_id=f"mem_{name}_candidate_distractor_{index}",
                    investigation_id=investigation_id,
                    memory_scope=memory_scope,
                    text=f"Unverified alternative clue: {alias}; distractor {index}.",
                    value=f"candidate_other_{index}",
                    semantic_key=f"{memory_scope}:candidate_other:{index}",
                    verification="provisional",
                ),
                investigation_id=investigation_id,
            )
    conflict_investigation = f"{name}_conflict"
    conflict_ids = {
        repository.record(
            _memory(
                memory_id=f"mem_{name}_conflict_{index}",
                investigation_id=conflict_investigation,
                memory_scope=memory_scope,
                text=(
                    f"Verified but disputed diagnosis for {alias}: "
                    f"alternative {index}."
                ),
                value=f"disputed_{index}",
                semantic_key=f"{memory_scope}:disputed:{index}",
                verification="verified",
            ),
            investigation_id=conflict_investigation,
        ).id
        for index in range(2)
        if name in _CONFLICT_SCOPES
    }
    return SeededScope(
        name,
        memory_scope,
        description,
        alias,
        frozenset(relevant_ids),
        frozenset(candidate_ids),
        frozenset(conflict_ids),
        (
            "low"
            if distractor_count <= 3
            else "medium"
            if distractor_count <= 5
            else "high"
        ),
        distractor_count,
        len(relevant_ids),
    )


def _memory(
    *,
    memory_id: str,
    investigation_id: str,
    memory_scope: str,
    text: str,
    value: str,
    semantic_key: str,
    verification: str,
    provenance_label: str | None = None,
) -> IncidentMemory:
    return IncidentMemory(
        id=memory_id,
        text=text,
        memory_type=(
            "episodic_incident"
            if verification == "verified"
            else "provisional_incident"
        ),
        verification=verification,
        confidence=0.92 if verification == "verified" else 0.74,
        provenance_ids=(provenance_label or f"{investigation_id}_evidence",),
        tags={
            "product": "forensics",
            "memory_scope": memory_scope,
            "subject": f"experiment:{investigation_id}",
            "predicate": "root_cause",
            "value": value,
            "semantic_key": semantic_key,
        },
        created_at=NOW,
        expires_at=None if verification == "verified" else NOW + timedelta(days=7),
    )


def _queries(
    scopes: list[SeededScope],
    case_count: int,
) -> list[MemoryQueryCase]:
    cases: list[MemoryQueryCase] = []
    remaining = case_count
    for group_index, (group, configured_size) in enumerate(_QUERY_GROUP_SIZES):
        size = min(configured_size, remaining)
        if size <= 0:
            break
        for index in range(size):
            scope = scopes[(index * (group_index + 1) + group_index) % len(scopes)]
            pattern = _QUERY_PATTERNS[
                (index * 7 + group_index * 3) % len(_QUERY_PATTERNS)
            ]
            query = pattern.format(
                description=scope.description,
                alias=scope.alias,
            )
            expanded_queries = _expanded_queries(group, scope, query)
            cases.append(
                MemoryQueryCase(group, scope, query, expanded_queries)
            )
        remaining -= size
    for index in range(remaining):
        scope = scopes[(index * 5 + 2) % len(scopes)]
        pattern = _QUERY_PATTERNS[(index * 11 + 4) % len(_QUERY_PATTERNS)]
        query = pattern.format(description=scope.description, alias=scope.alias)
        cases.append(
            MemoryQueryCase(
                "sparse_context",
                scope,
                query,
                _expanded_queries("sparse_context", scope, query),
            )
        )
    return cases


def _expanded_queries(
    group: str,
    scope: SeededScope,
    query: str,
) -> tuple[str, ...]:
    if group == "complete_context":
        return (query, scope.description, scope.alias)
    if group == "metric_only":
        return (query, f"checkout conversion changed: {scope.description}")
    if group == "segment_only":
        return (query, f"affected cohort: {scope.alias}")
    if group == "event_heavy":
        return (
            query,
            f"recent release and business event: {scope.alias}",
            "recent event with incomplete platform metadata",
        )
    # 信息不足时不强行补写通用症状，避免宽泛 query 把无关记忆抬到前排。
    return (query,)


def _promotion_evaluation(
    store: ExperimentStore,
    repository: PersistentIncidentMemoryRepository,
    *,
    episodes: int,
) -> dict[str, object]:
    labels: list[bool] = []
    baseline_predictions: list[bool] = []
    current_predictions: list[bool] = []
    rng = Random(20260820)
    weighted_patterns = (
        ("eligible", 0.23),
        ("eligible_key_drift", 0.11),
        ("provisional", 0.13),
        ("mixed", 0.08),
        ("conflict", 0.08),
        ("insufficient", 0.12),
        ("correlated", 0.11),
        ("feedback_only", 0.07),
        ("stale_scope", 0.07),
    )
    population = [item[0] for item in weighted_patterns]
    weights = [item[1] for item in weighted_patterns]
    sampled_patterns = rng.choices(population, weights=weights, k=episodes)
    for episode, pattern in enumerate(sampled_patterns):
        scope = f"promotion_{episode}:v1"
        target_id = ""
        support_count = 2 if pattern == "insufficient" else 3
        for support in range(support_count):
            investigation_id = f"promotion_{episode}_{support}"
            verification = (
                "provisional"
                if pattern == "provisional" or (pattern == "mixed" and support == 2)
                else "verified"
            )
            semantic_key = (
                f"{scope}:repeated_finding:{support}"
                if pattern == "eligible_key_drift"
                else f"{scope}:repeated_finding"
            )
            provenance_label = {
                "correlated": f"shared_metric_snapshot_{episode}",
                "feedback_only": f"shared_feedback_{episode}",
                "stale_scope": f"legacy_schema_{episode}",
            }.get(pattern)
            target_id = repository.record(
                _memory(
                    memory_id=f"mem_promotion_{episode}_{support}",
                    investigation_id=investigation_id,
                    memory_scope=scope,
                    text=f"Repeated finding for promotion episode {episode}.",
                    value="repeated_finding",
                    semantic_key=semantic_key,
                    verification=verification,
                    provenance_label=provenance_label,
                ),
                investigation_id=investigation_id,
            ).id
            if pattern == "conflict" and support == 0:
                repository.record(
                    _memory(
                        memory_id=f"mem_promotion_{episode}_conflict",
                        investigation_id=investigation_id,
                        memory_scope=scope,
                        text=(
                            "Conflicting verified finding for promotion episode "
                            f"{episode}."
                        ),
                        value="conflicting_finding",
                        semantic_key=f"{scope}:conflicting_finding",
                        verification="verified",
                    ),
                    investigation_id=investigation_id,
                )
        with store.session_factory() as db:
            record = db.get(IncidentMemoryRecord, target_id)
            pending_conflict = db.scalar(
                select(MemoryConflictRecord.id).where(
                    MemoryConflictRecord.status == "pending",
                    or_(
                        MemoryConflictRecord.memory_id == target_id,
                        MemoryConflictRecord.conflicting_memory_id == target_id,
                    ),
                )
            )
        label = pattern in {"eligible", "eligible_key_drift"}
        labels.append(label)
        baseline_predictions.append(
            bool(record.semantic_key and record.support_count >= 3)
        )
        current_predictions.append(
            record.verification == "stable" and pending_conflict is None
        )
    return {
        "baseline_precision": _classification_precision(labels, baseline_predictions),
        "current_precision": _classification_precision(labels, current_predictions),
        "baseline_recall": _classification_recall(labels, baseline_predictions),
        "current_recall": _classification_recall(labels, current_predictions),
        "baseline_premature": _premature_rows(labels, baseline_predictions),
        "current_premature": _premature_rows(labels, current_predictions),
        "baseline_accuracy": [
            float(label == prediction)
            for label, prediction in zip(labels, baseline_predictions, strict=True)
        ],
        "current_accuracy": [
            float(label == prediction)
            for label, prediction in zip(labels, current_predictions, strict=True)
        ],
        "pattern_counts": dict(sorted(Counter(sampled_patterns).items())),
    }


def _classification_precision(
    labels: list[bool],
    predictions: list[bool],
) -> float:
    predicted_positive = sum(predictions)
    true_positives = sum(
        label and prediction
        for label, prediction in zip(labels, predictions, strict=True)
    )
    return true_positives / predicted_positive if predicted_positive else 1.0


def _classification_recall(
    labels: list[bool],
    predictions: list[bool],
) -> float:
    return sum(
        label and prediction
        for label, prediction in zip(labels, predictions, strict=True)
    ) / sum(labels)


def _premature_rows(labels: list[bool], predictions: list[bool]) -> list[float]:
    return [
        float(prediction)
        for label, prediction in zip(labels, predictions, strict=True)
        if not label
    ]


def _hit_rate(ranking: list[str], relevant: frozenset[str], k: int) -> float:
    return float(bool(set(ranking[:k]) & relevant))


def _ndcg_at_k(ranking: list[str], relevant: frozenset[str], k: int) -> float:
    dcg = sum(
        1 / log2(rank + 1)
        for rank, item in enumerate(ranking[:k], start=1)
        if item in relevant
    )
    ideal_hits = min(len(relevant), k)
    idcg = sum(1 / log2(rank + 1) for rank in range(1, ideal_hits + 1))
    return dcg / idcg if idcg else 1.0


def _average_precision_at_k(
    ranking: list[str],
    relevant: frozenset[str],
    k: int,
) -> float:
    hits = 0
    precision_sum = 0.0
    for rank, item in enumerate(ranking[:k], start=1):
        if item not in relevant:
            continue
        hits += 1
        precision_sum += hits / rank
    denominator = min(len(relevant), k)
    return precision_sum / denominator if denominator else 1.0


def _mean(values: list[float]) -> float:
    return sum(values) / len(values) if values else 0.0


def _recall(ranking: list[str], relevant: frozenset[str]) -> float:
    return len(set(ranking) & relevant) / len(relevant) if relevant else 1.0


def _mrr(ranking: list[str], relevant: frozenset[str]) -> float:
    rank = next(
        (
            index
            for index, item in enumerate(ranking, start=1)
            if item in relevant
        ),
        None,
    )
    return 0.0 if rank is None else 1.0 / rank


def _comparison(
    metric: str,
    direction: MetricDirection,
    baseline: list[float],
    current: list[float],
    seed: int,
    baseline_name: str = "single_query_bm25_lexical_rerank",
) -> MetricComparison:
    interval = paired_bootstrap_delta(baseline, current, samples=1_000, seed=seed)
    return MetricComparison.from_values(
        metric=metric,
        direction=direction,
        baseline_name=baseline_name,
        baseline_value=sum(baseline) / len(baseline),
        current_name="layered_trusted_candidate_memory",
        current_value=sum(current) / len(current),
        ci95_low=interval.low,
        ci95_high=interval.high,
        sample_size=len(current),
        units="proportion",
    )


def _point_comparison(
    metric: str,
    direction: MetricDirection,
    baseline: float,
    current: float,
    sample_size: int,
) -> MetricComparison:
    return MetricComparison.from_values(
        metric=metric,
        direction=direction,
        baseline_name="three_support_promotion_rule",
        baseline_value=baseline,
        current_name="layered_trusted_candidate_memory",
        current_value=current,
        ci95_low=None,
        ci95_high=None,
        sample_size=sample_size,
        units="proportion",
    )
