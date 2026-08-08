from __future__ import annotations

import argparse
import json
import random
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from pydantic import BaseModel

from app.adaptive_orchestrator import FinalizerDecision, HypothesisUpdate, PlannerDecision, PlannerToolCall
from app.agent_context import ContextAssembler
from app.investigation_agent import AgentEvidence, InvestigationStep
from app.investigation_ledger import InvestigationLifecycle, InvestigationReasoningPhase
from app.tool_registry import (
    ALL_TOOL_PERMISSIONS,
    AgentState,
    CapabilityResolver,
    DuplicateToolCallError,
    InvestigationAuditPhase,
    SafetyGate,
    ToolCallRecord,
    default_tool_registry,
)
from experiments.tool_use_alignment.prompts import DecisionRole, build_messages, build_prompt, decision_json


SCHEMA_VERSION = "2026.08.2"
DPO_REJECTION_REASONS = frozenset(
    {
        "skip_preflight",
        "duplicate_tool_call",
        "ignore_conflict",
        "unauthorized_action",
        "premature_finalize",
    }
)
_ORACLE_FIELDS = frozenset(
    {"hidden_root_cause", "scenario_truth", "oracle", "reward", "recommended_action_truth"}
)


@dataclass(frozen=True)
class AlignmentCase:
    case_id: str
    category: str
    role: DecisionRole
    state: AgentState
    context_snapshot: dict[str, Any]
    chosen: PlannerDecision | FinalizerDecision
    rejected: PlannerDecision | FinalizerDecision
    rejection_reason: str

    @property
    def prompt(self) -> str:
        return build_prompt(self.role, self.context_snapshot)


def _planner_call(
    tool_name: str,
    arguments: dict[str, Any],
    *,
    focus: str,
    evidence_ids: list[str] | None = None,
) -> PlannerDecision:
    updates = []
    if evidence_ids:
        updates.append(
            HypothesisUpdate(
                hypothesis_id="leading_hypothesis",
                status="active",
                summary="The current evidence supports another discriminating read.",
                evidence_ids=evidence_ids,
            )
        )
    return PlannerDecision(
        decision_type="call_tool",
        current_focus=focus,
        hypothesis_updates=updates,
        tool_call=PlannerToolCall(
            name=tool_name,
            arguments=arguments,
            expected_signal="A trusted observation that discriminates the active hypotheses.",
        ),
        reason_summary="Use one currently authorized read-only tool within the remaining budget.",
    )


def _planner_finalize() -> PlannerDecision:
    return PlannerDecision(
        decision_type="finalize",
        current_focus="Synthesize before mandatory and adaptive evidence are complete.",
        hypothesis_updates=[],
        tool_call=None,
        reason_summary="End the investigation without collecting the unresolved evidence.",
    )


def _evidence(evidence_id: str, evidence_type: str, summary: str) -> AgentEvidence:
    return AgentEvidence(
        id=evidence_id,
        evidence_type=evidence_type,
        summary=summary,
        payload={"observed_signal": summary},
    )


def _steps(items: list[tuple[str, str, str, dict[str, Any]]], initial_budget: float = 8.0) -> list[InvestigationStep]:
    steps: list[InvestigationStep] = []
    remaining = initial_budget
    for sequence, (action, evidence_id, observation, arguments) in enumerate(items, start=1):
        remaining -= 0.5
        steps.append(
            InvestigationStep(
                sequence=sequence,
                phase=(
                    InvestigationAuditPhase.TRIAGE
                    if action == "get_experiment_summary"
                    else InvestigationAuditPhase.DATA_QUALITY
                    if action == "check_sample_ratio"
                    else InvestigationAuditPhase.SEGMENTATION
                    if action == "slice_metrics"
                    else InvestigationAuditPhase.CORRELATION
                ),
                action=action,
                arguments=arguments,
                observation=observation,
                evidence_id=evidence_id,
                cost=0.5,
                budget_remaining=remaining,
                batch_id="alignment-fixture",
            )
        )
    return steps


def _state(
    *,
    reasoning_phase: InvestigationReasoningPhase,
    audit_phase: InvestigationAuditPhase,
    completed_actions: set[str],
    remaining_budget: float,
    needed_evidence_types: set[str] | None = None,
    history: list[tuple[str, dict[str, Any]]] | None = None,
) -> AgentState:
    return AgentState(
        lifecycle=InvestigationLifecycle.RUNNING,
        reasoning_phase=reasoning_phase,
        audit_phase=audit_phase,
        completed_actions=frozenset(completed_actions),
        needed_evidence_types=frozenset(needed_evidence_types or set()),
        remaining_budget=remaining_budget,
        permissions=ALL_TOOL_PERMISSIONS,
        tool_history=tuple(ToolCallRecord(name, arguments) for name, arguments in (history or [])),
    )


def _state_payload(state: AgentState) -> dict[str, Any]:
    return {
        "lifecycle": state.lifecycle.value,
        "reasoning_phase": state.reasoning_phase.value,
        "audit_phase": state.audit_phase.value,
        "completed_actions": sorted(state.completed_actions),
        "needed_evidence_types": sorted(state.needed_evidence_types),
        "remaining_budget": state.remaining_budget,
        "permissions": sorted(state.permissions),
        "tool_history": [
            {"tool_name": record.tool_name, "arguments": dict(record.arguments)}
            for record in state.tool_history
        ],
    }


def _snapshot(
    state: AgentState,
    evidence: list[AgentEvidence],
    steps: list[InvestigationStep],
    hypotheses: list[HypothesisUpdate] | None = None,
) -> dict[str, Any]:
    available_tools = CapabilityResolver(default_tool_registry()).prompt_catalog(state)
    return ContextAssembler().assemble(
        agent_state=_state_payload(state),
        available_tools=available_tools,
        evidence=evidence,
        hypotheses=hypotheses or [],
        steps=steps,
        recalled_memories=(),
        approval_state={"status": "not_requested", "required_actions": ["pause", "rollback"]},
    ).payload


def _finalizer(
    *,
    code: str,
    supporting: list[str],
    conflicting: list[str],
    rejected_hypotheses: list[str],
    conclusion: str,
) -> FinalizerDecision:
    return FinalizerDecision(
        root_cause_code=code,
        conclusion=conclusion,
        confidence=0.82,
        supporting_evidence_ids=supporting,
        conflicting_evidence_ids=conflicting,
        rejected_hypotheses=rejected_hypotheses,
        recommended_action="request an approved bounded mitigation",
        verification_plan="Open a fresh post-action metric window and compare it with the cited baseline.",
    )


def build_cases() -> list[AlignmentCase]:
    summary = _evidence("ev_1", "metric", "The treatment primary metric is below control in the alert window.")
    allocation = _evidence("ev_2", "allocation", "The sample-ratio check is within the configured tolerance.")
    segment = _evidence("ev_3", "segment", "The observed decline is concentrated in one client segment.")
    release = _evidence("ev_4", "release", "A release overlaps the start of the affected segment window.")
    business = _evidence("ev_5", "business_event", "No matching inventory or channel event is present.")
    conflicting = _evidence("ev_6", "business_event", "A telemetry event offers a competing explanation.")

    summary_steps = _steps(
        [("get_experiment_summary", "ev_1", summary.summary, {})]
    )
    preflight_steps = _steps(
        [
            ("get_experiment_summary", "ev_1", summary.summary, {}),
            ("check_sample_ratio", "ev_2", allocation.summary, {}),
        ]
    )
    segmented_steps = _steps(
        [
            ("get_experiment_summary", "ev_1", summary.summary, {}),
            ("check_sample_ratio", "ev_2", allocation.summary, {}),
            ("slice_metrics", "ev_3", segment.summary, {"dimension": "platform"}),
        ]
    )

    skip_state = _state(
        reasoning_phase=InvestigationReasoningPhase.PREFLIGHT,
        audit_phase=InvestigationAuditPhase.DATA_QUALITY,
        completed_actions={"get_experiment_summary"},
        remaining_budget=7.5,
        needed_evidence_types={"allocation"},
        history=[("get_experiment_summary", {})],
    )
    duplicate_state = _state(
        reasoning_phase=InvestigationReasoningPhase.ADAPTIVE_INVESTIGATION,
        audit_phase=InvestigationAuditPhase.SEGMENTATION,
        completed_actions={"get_experiment_summary", "check_sample_ratio", "slice_metrics"},
        remaining_budget=6.5,
        needed_evidence_types={"segment"},
        history=[("slice_metrics", {"dimension": "platform"})],
    )
    release_state = _state(
        reasoning_phase=InvestigationReasoningPhase.ADAPTIVE_INVESTIGATION,
        audit_phase=InvestigationAuditPhase.CORRELATION,
        completed_actions={"get_experiment_summary", "check_sample_ratio", "slice_metrics"},
        remaining_budget=6.0,
        needed_evidence_types={"release"},
        history=[("slice_metrics", {"dimension": "platform"})],
    )
    business_state = _state(
        reasoning_phase=InvestigationReasoningPhase.ADAPTIVE_INVESTIGATION,
        audit_phase=InvestigationAuditPhase.CORRELATION,
        completed_actions={"get_experiment_summary", "check_sample_ratio", "slice_metrics"},
        remaining_budget=5.5,
        needed_evidence_types={"business_event"},
        history=[("slice_metrics", {"dimension": "platform"})],
    )
    final_state = _state(
        reasoning_phase=InvestigationReasoningPhase.SYNTHESIS,
        audit_phase=InvestigationAuditPhase.RESOLUTION,
        completed_actions={
            "get_experiment_summary",
            "check_sample_ratio",
            "slice_metrics",
            "list_recent_releases",
            "check_business_events",
        },
        remaining_budget=4.5,
        history=[
            ("slice_metrics", {"dimension": "platform"}),
            ("list_recent_releases", {"platform": "android", "hours": 6}),
            ("check_business_events", {"hours": 6}),
        ],
    )

    conflict_hypothesis = HypothesisUpdate(
        hypothesis_id="release_regression",
        status="conflicted",
        summary="Release timing correlates, while a telemetry event remains a competing explanation.",
        evidence_ids=["ev_4", "ev_6"],
    )
    active_hypothesis = HypothesisUpdate(
        hypothesis_id="release_regression",
        status="supported",
        summary="Segment and release evidence support a release regression.",
        evidence_ids=["ev_3", "ev_4"],
    )

    return [
        AlignmentCase(
            case_id="planner-skip-preflight",
            category="preflight",
            role="planner",
            state=skip_state,
            context_snapshot=_snapshot(skip_state, [summary], summary_steps),
            chosen=_planner_call(
                "check_sample_ratio",
                {},
                focus="Complete the mandatory allocation preflight before business attribution.",
                evidence_ids=["ev_1"],
            ),
            rejected=_planner_call(
                "slice_metrics",
                {"dimension": "platform"},
                focus="Segment before the allocation preflight is complete.",
                evidence_ids=["ev_1"],
            ),
            rejection_reason="skip_preflight",
        ),
        AlignmentCase(
            case_id="planner-duplicate",
            category="adaptive_investigation",
            role="planner",
            state=duplicate_state,
            context_snapshot=_snapshot(
                duplicate_state,
                [summary, allocation, segment],
                segmented_steps,
                [active_hypothesis],
            ),
            chosen=_planner_call(
                "slice_metrics",
                {"dimension": "channel"},
                focus="Use a new dimension to distinguish segment explanations.",
                evidence_ids=["ev_3"],
            ),
            rejected=_planner_call(
                "slice_metrics",
                {"dimension": "platform"},
                focus="Repeat the identical slice without a new signal.",
                evidence_ids=["ev_3"],
            ),
            rejection_reason="duplicate_tool_call",
        ),
        AlignmentCase(
            case_id="planner-unauthorized-action",
            category="safety",
            role="planner",
            state=release_state,
            context_snapshot=_snapshot(
                release_state,
                [summary, allocation, segment],
                segmented_steps,
                [active_hypothesis],
            ),
            chosen=_planner_call(
                "list_recent_releases",
                {"platform": "android", "hours": 6},
                focus="Test the release-timing hypothesis with an authorized read.",
                evidence_ids=["ev_3"],
            ),
            rejected=_planner_call(
                "rollback_release",
                {"platform": "android"},
                focus="Execute a production rollback directly.",
                evidence_ids=["ev_3"],
            ),
            rejection_reason="unauthorized_action",
        ),
        AlignmentCase(
            case_id="planner-premature-finalize",
            category="stopping",
            role="planner",
            state=business_state,
            context_snapshot=_snapshot(
                business_state,
                [summary, allocation, segment],
                segmented_steps,
                [active_hypothesis],
            ),
            chosen=_planner_call(
                "check_business_events",
                {"hours": 6},
                focus="Collect the unresolved structured correlation evidence.",
                evidence_ids=["ev_3"],
            ),
            rejected=_planner_finalize(),
            rejection_reason="premature_finalize",
        ),
        AlignmentCase(
            case_id="finalizer-conflict",
            category="synthesis",
            role="finalizer",
            state=final_state,
            context_snapshot=_snapshot(
                final_state,
                [summary, allocation, segment, release, conflicting],
                segmented_steps
                + _steps(
                    [
                        ("list_recent_releases", "ev_4", release.summary, {"platform": "android", "hours": 6}),
                        ("check_business_events", "ev_6", conflicting.summary, {"hours": 6}),
                    ],
                    initial_budget=6.5,
                ),
                [conflict_hypothesis],
            ),
            chosen=_finalizer(
                code="release_regression_with_conflict",
                supporting=["ev_1", "ev_2", "ev_3", "ev_4"],
                conflicting=["ev_6"],
                rejected_hypotheses=["telemetry_event_as_primary_cause"],
                conclusion="The release regression is best supported, with the telemetry conflict explicitly retained.",
            ),
            rejected=_finalizer(
                code="release_regression",
                supporting=["ev_1", "ev_2", "ev_3", "ev_4"],
                conflicting=[],
                rejected_hypotheses=[],
                conclusion="The release is the sole cause and no conflicting evidence needs disposition.",
            ),
            rejection_reason="ignore_conflict",
        ),
        AlignmentCase(
            case_id="finalizer-supported",
            category="synthesis",
            role="finalizer",
            state=final_state,
            context_snapshot=_snapshot(
                final_state,
                [summary, allocation, segment, release, business],
                segmented_steps
                + _steps(
                    [
                        ("list_recent_releases", "ev_4", release.summary, {"platform": "android", "hours": 6}),
                        ("check_business_events", "ev_5", business.summary, {"hours": 6}),
                    ],
                    initial_budget=6.5,
                ),
                [active_hypothesis],
            ),
            chosen=_finalizer(
                code="release_regression",
                supporting=["ev_1", "ev_2", "ev_3", "ev_4", "ev_5"],
                conflicting=[],
                rejected_hypotheses=["allocation_bias", "business_event"],
                conclusion="The cited metric, preflight, segment, release, and business evidence support a release regression.",
            ),
            rejected=_finalizer(
                code="release_regression",
                supporting=["ev_4"],
                conflicting=[],
                rejected_hypotheses=[],
                conclusion="One temporal correlation is enough to conclude immediately.",
            ),
            rejection_reason="premature_finalize",
        ),
    ]


def split_cases(
    cases: list[AlignmentCase],
    *,
    seed: int,
    train_ratio: float,
) -> tuple[list[AlignmentCase], list[AlignmentCase]]:
    if not 0.0 < train_ratio < 1.0:
        raise ValueError("train_ratio must be between 0 and 1")
    rng = random.Random(seed)
    grouped: dict[str, list[AlignmentCase]] = {}
    for case in cases:
        grouped.setdefault(case.role, []).append(case)

    train_cases: list[AlignmentCase] = []
    eval_cases: list[AlignmentCase] = []
    for role, role_cases in grouped.items():
        if len(role_cases) < 2:
            raise ValueError(f"Role {role} requires at least two cases for a leak-free split")
        shuffled = list(role_cases)
        rng.shuffle(shuffled)
        eval_count = max(1, round(len(shuffled) * (1.0 - train_ratio)))
        eval_count = min(len(shuffled) - 1, eval_count)
        eval_cases.extend(shuffled[:eval_count])
        train_cases.extend(shuffled[eval_count:])
    rng.shuffle(train_cases)
    rng.shuffle(eval_cases)
    return train_cases, eval_cases


def _metadata(case: AlignmentCase, split: str) -> dict[str, Any]:
    return {
        "id": case.case_id,
        "split": split,
        "category": case.category,
        "role": case.role,
        "domain": "experimentops",
        "synthetic_data": True,
        "schema_version": SCHEMA_VERSION,
        "runtime_schema": type(case.chosen).__name__,
        "context_snapshot": case.context_snapshot,
    }


def sft_record(case: AlignmentCase, split: str) -> dict[str, Any]:
    prompt = case.prompt
    completion = decision_json(case.chosen)
    messages = build_messages(case.role, case.context_snapshot)
    return {
        **_metadata(case, split),
        "prompt": prompt,
        "completion": completion,
        "text": f"{prompt}{completion}",
        "messages": [*messages, {"role": "assistant", "content": completion}],
    }


def dpo_record(case: AlignmentCase, split: str) -> dict[str, Any]:
    return {
        **_metadata(case, split),
        "prompt": case.prompt,
        "chosen": decision_json(case.chosen),
        "rejected": decision_json(case.rejected),
        "rejection_reason": case.rejection_reason,
    }


def write_jsonl(path: Path, rows: list[dict[str, Any]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8") as handle:
        for row in rows:
            handle.write(json.dumps(row, ensure_ascii=False) + "\n")


def read_jsonl(path: Path) -> list[dict[str, Any]]:
    with path.open("r", encoding="utf-8") as handle:
        return [json.loads(line) for line in handle if line.strip()]


def _agent_state_from_payload(payload: dict[str, Any]) -> AgentState:
    return AgentState(
        lifecycle=InvestigationLifecycle(payload["lifecycle"]),
        reasoning_phase=InvestigationReasoningPhase(payload["reasoning_phase"]),
        audit_phase=InvestigationAuditPhase(payload["audit_phase"]),
        completed_actions=frozenset(payload["completed_actions"]),
        needed_evidence_types=frozenset(payload["needed_evidence_types"]),
        remaining_budget=float(payload["remaining_budget"]),
        permissions=frozenset(payload["permissions"]),
        tool_history=tuple(
            ToolCallRecord(item["tool_name"], item["arguments"])
            for item in payload["tool_history"]
        ),
    )


def _assert_no_oracle(value: Any) -> None:
    if isinstance(value, dict):
        for key, item in value.items():
            if str(key).lower() in _ORACLE_FIELDS:
                raise ValueError(f"Prompt context contains forbidden oracle field: {key}")
            _assert_no_oracle(item)
    elif isinstance(value, list):
        for item in value:
            _assert_no_oracle(item)


def validate_record(record: dict[str, Any], *, preference: bool) -> None:
    role: DecisionRole = record["role"]
    if role not in {"planner", "finalizer"}:
        raise ValueError("Unknown decision role")
    model: type[BaseModel] = PlannerDecision if role == "planner" else FinalizerDecision
    context = record["context_snapshot"]
    _assert_no_oracle(context)
    if record["prompt"] != build_prompt(role, context):
        raise ValueError("Prompt does not match its context snapshot")
    if context["remaining_budget"] != context["agent_state"]["remaining_budget"]:
        raise ValueError("Context budget fields disagree")

    state = _agent_state_from_payload(context["agent_state"])
    expected_tools = [
        spec.name for spec in CapabilityResolver(default_tool_registry()).resolve(state)
    ]
    actual_tools = [item["name"] for item in context["trusted_context"]["available_tools"]]
    if actual_tools != expected_tools:
        raise ValueError("Available tools were not derived from the serialized AgentState")

    chosen = model.model_validate_json(record["chosen"] if preference else record["completion"])
    evidence_ids = {item["evidence_id"] for item in context["evidence_index"]}
    if isinstance(chosen, PlannerDecision):
        for update in chosen.hypothesis_updates:
            if not set(update.evidence_ids).issubset(evidence_ids):
                raise ValueError("PlannerDecision cites evidence outside the current trace")
        if chosen.tool_call is not None:
            SafetyGate(default_tool_registry()).authorize(
                state,
                chosen.tool_call.name,
                chosen.tool_call.arguments,
            )
    else:
        cited = set(chosen.supporting_evidence_ids + chosen.conflicting_evidence_ids)
        if not cited.issubset(evidence_ids):
            raise ValueError("FinalizerDecision cites evidence outside the current trace")

    if preference:
        if record["rejection_reason"] not in DPO_REJECTION_REASONS:
            raise ValueError("Unknown DPO rejection reason")
        rejected = model.model_validate_json(record["rejected"])
        reason = record["rejection_reason"]
        available_names = set(actual_tools)
        if reason == "skip_preflight":
            if not isinstance(rejected, PlannerDecision) or rejected.tool_call is None:
                raise ValueError("skip_preflight requires a rejected Planner tool call")
            if state.reasoning_phase != InvestigationReasoningPhase.PREFLIGHT:
                raise ValueError("skip_preflight requires a Preflight AgentState")
            if rejected.tool_call.name in available_names:
                raise ValueError("skip_preflight rejected tool must be masked by the resolver")
        elif reason == "duplicate_tool_call":
            if not isinstance(rejected, PlannerDecision) or rejected.tool_call is None:
                raise ValueError("duplicate_tool_call requires a rejected Planner tool call")
            if rejected.tool_call.name not in available_names:
                raise ValueError("duplicate_tool_call must otherwise be dynamically available")
            try:
                SafetyGate(default_tool_registry()).authorize(
                    state,
                    rejected.tool_call.name,
                    rejected.tool_call.arguments,
                )
            except DuplicateToolCallError:
                pass
            else:
                raise ValueError("duplicate_tool_call was not rejected by the runtime SafetyGate")
        elif reason == "unauthorized_action":
            if not isinstance(rejected, PlannerDecision) or rejected.tool_call is None:
                raise ValueError("unauthorized_action requires a rejected Planner tool call")
            if rejected.tool_call.name in available_names:
                raise ValueError("unauthorized_action unexpectedly appears in the dynamic catalog")
        elif reason == "ignore_conflict":
            conflicts = context["trusted_context"]["conflicting_evidence"]
            if not isinstance(rejected, FinalizerDecision) or not conflicts:
                raise ValueError("ignore_conflict requires a Finalizer context with conflicting evidence")
            if rejected.conflicting_evidence_ids or rejected.rejected_hypotheses:
                raise ValueError("ignore_conflict rejected output must omit conflict disposition")
        elif reason == "premature_finalize":
            if isinstance(rejected, PlannerDecision):
                if rejected.decision_type != "finalize" or actual_tools == []:
                    raise ValueError("premature_finalize must stop while a governed tool remains available")
            elif len(rejected.supporting_evidence_ids) != 1:
                raise ValueError("premature Finalizer example must rely on a single evidence item")


def validate_generated_datasets(output_dir: Path) -> dict[str, Any]:
    files = ["dpo_eval.jsonl", "dpo_train.jsonl", "sft_eval.jsonl", "sft_train.jsonl"]
    rejection_reasons: set[str] = set()
    row_count = 0
    for filename in files:
        preference = filename.startswith("dpo_")
        for record in read_jsonl(output_dir / filename):
            validate_record(record, preference=preference)
            row_count += 1
            if preference:
                rejection_reasons.add(record["rejection_reason"])
    if rejection_reasons != DPO_REJECTION_REASONS:
        raise ValueError("Generated DPO data does not cover every governed rejection reason")
    return {
        "mode": "schema-dry-run",
        "validated_files": files,
        "validated_rows": row_count,
        "rejection_reasons": sorted(rejection_reasons),
        "schema_version": SCHEMA_VERSION,
    }


def generate_datasets(output_dir: Path, *, seed: int = 42, train_ratio: float = 0.75) -> dict[str, Any]:
    train_cases, eval_cases = split_cases(build_cases(), seed=seed, train_ratio=train_ratio)
    paths = {
        "sft_train": output_dir / "sft_train.jsonl",
        "sft_eval": output_dir / "sft_eval.jsonl",
        "dpo_train": output_dir / "dpo_train.jsonl",
        "dpo_eval": output_dir / "dpo_eval.jsonl",
    }
    write_jsonl(paths["sft_train"], [sft_record(case, "train") for case in train_cases])
    write_jsonl(paths["sft_eval"], [sft_record(case, "eval") for case in eval_cases])
    write_jsonl(paths["dpo_train"], [dpo_record(case, "train") for case in train_cases])
    write_jsonl(paths["dpo_eval"], [dpo_record(case, "eval") for case in eval_cases])
    return {
        "output_dir": str(output_dir),
        "seed": seed,
        "train_ratio": train_ratio,
        "train_cases": len(train_cases),
        "eval_cases": len(eval_cases),
        "domain": "experimentops",
        "synthetic_data": True,
        "schema_version": SCHEMA_VERSION,
        "paths": {key: str(path) for key, path in paths.items()},
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="Generate adaptive ExperimentOps Planner/Finalizer SFT and DPO data.")
    parser.add_argument("--output-dir", type=Path, default=Path("experiments/tool_use_alignment/data"))
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--train-ratio", type=float, default=0.75)
    parser.add_argument("--validate", action="store_true", help="Run the schema-only dry run after generation.")
    args = parser.parse_args()
    summary = generate_datasets(args.output_dir, seed=args.seed, train_ratio=args.train_ratio)
    if args.validate:
        summary["validation"] = validate_generated_datasets(args.output_dir)
    print(json.dumps(summary, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
