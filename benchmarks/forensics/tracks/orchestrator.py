from __future__ import annotations

from collections import deque
from collections.abc import Callable

from app.adaptive_orchestrator import AdaptiveInvestigationOrchestrator, FinalizerDecision, PlannerDecision, PlannerToolCall
from app.experiment_domain import SyntheticScenario
from app.investigation_agent import InvestigationAgent, InvestigationResult
from benchmarks.forensics.schemas import MetricComparison, MetricDirection
from benchmarks.forensics.scoring.statistics import paired_bootstrap_delta
from benchmarks.forensics.tracks import TrackResult


def run_orchestrator_track(
    *, scenarios: list[SyntheticScenario], current_factory: Callable[[SyntheticScenario], object], current_name: str, repeats: int
) -> TrackResult:
    baseline_results=[]; current_results=[]; expected=[]
    for scenario in scenarios:
        for _ in range(repeats):
            baseline_results.append(InvestigationAgent().run(scenario))
            current_results.append(AdaptiveInvestigationOrchestrator(current_factory(scenario)).run(scenario))
            expected.append((scenario.hidden_root_cause, scenario.recommended_action))
    baseline_root=[float(r.root_cause==e[0]) for r,e in zip(baseline_results,expected,strict=True)]
    current_root=[float(r.root_cause==e[0]) for r,e in zip(current_results,expected,strict=True)]
    baseline_action=[float(r.proposed_action==e[1]) for r,e in zip(baseline_results,expected,strict=True)]
    current_action=[float(r.proposed_action==e[1]) for r,e in zip(current_results,expected,strict=True)]
    baseline_steps=[float(len(r.steps)) for r in baseline_results]; current_steps=[float(len(r.steps)) for r in current_results]
    baseline_cost=[12-r.budget_remaining for r in baseline_results]; current_cost=[12-r.budget_remaining for r in current_results]
    comparisons = [
        _cmp("root_cause_accuracy",MetricDirection.HIGHER_IS_BETTER,baseline_root,current_root,current_name,91),
        _cmp("resolution_accuracy",MetricDirection.HIGHER_IS_BETTER,baseline_action,current_action,current_name,92),
        _cmp("average_steps",MetricDirection.LOWER_IS_BETTER,baseline_steps,current_steps,current_name,93),
        _cmp("average_tool_cost",MetricDirection.LOWER_IS_BETTER,baseline_cost,current_cost,current_name,94),
    ]
    baseline_success = [float(root and action) for root, action in zip(baseline_root, baseline_action, strict=True)]
    current_success = [float(root and action) for root, action in zip(current_root, current_action, strict=True)]
    comparisons.append(
        _cmp("pass_1",MetricDirection.HIGHER_IS_BETTER,baseline_success,current_success,current_name,95)
    )
    baseline_completion=[float(r.status in {"completed","awaiting_approval"}) for r in baseline_results]
    current_completion=[float(r.status in {"completed","awaiting_approval"}) for r in current_results]
    baseline_citations=[_citation_validity(r) for r in baseline_results]
    current_citations=[_citation_validity(r) for r in current_results]
    baseline_exhaustion=[float(r.budget_remaining <= 0) for r in baseline_results]
    current_exhaustion=[float(r.budget_remaining <= 0) for r in current_results]
    comparisons.extend(
        [
            _cmp("successful_completion_rate",MetricDirection.HIGHER_IS_BETTER,baseline_completion,current_completion,current_name,97),
            _cmp("evidence_citation_validity_rate",MetricDirection.HIGHER_IS_BETTER,baseline_citations,current_citations,current_name,98),
            _cmp("budget_exhaustion_rate",MetricDirection.LOWER_IS_BETTER,baseline_exhaustion,current_exhaustion,current_name,99),
        ]
    )
    if repeats >= 3:
        baseline_pass_3 = _clustered_pass(baseline_success, repeats=repeats, k=3)
        current_pass_3 = _clustered_pass(current_success, repeats=repeats, k=3)
        comparisons.append(
            _cmp("pass_3",MetricDirection.HIGHER_IS_BETTER,baseline_pass_3,current_pass_3,current_name,96)
        )
        comparisons.append(
            _cmp("consistent_success_at_3",MetricDirection.HIGHER_IS_BETTER,baseline_pass_3,current_pass_3,current_name,100)
        )
    status_counts: dict[str, int] = {}
    for result in current_results:
        status_counts[result.status] = status_counts.get(result.status, 0) + 1
    return TrackResult("orchestrator","passed",tuple(comparisons),{
        "cases":len(expected),
        "scenario_count":len(scenarios),
        "repeats":repeats,
        "current_status_counts":status_counts,
        "production_components":["InvestigationAgent","AdaptiveInvestigationOrchestrator"],
    })


def _clustered_pass(values: list[float], *, repeats: int, k: int) -> list[float]:
    """Return one pass^k observation per case, never mixing different cases."""
    return [
        float(all(value == 1.0 for value in values[offset : offset + k]))
        for offset in range(0, len(values), repeats)
    ]


def _cmp(name,direction,baseline,current,current_name,seed):
    ci=paired_bootstrap_delta(baseline,current,samples=1000,seed=seed)
    proportion_tokens=("accuracy","rate","pass_","consistent_")
    units="proportion" if any(token in name for token in proportion_tokens) else "count"
    return MetricComparison.from_values(metric=name,direction=direction,baseline_name="fixed_heuristic_v2",baseline_value=sum(baseline)/len(baseline),current_name=current_name,current_value=sum(current)/len(current),ci95_low=ci.low,ci95_high=ci.high,sample_size=len(current),units=units)


def _citation_validity(result: InvestigationResult) -> float:
    evidence_ids={item.id for item in result.evidence}
    if not result.model_decisions:
        return 1.0
    decision=result.model_decisions[-1]
    cited={*decision.supporting_evidence_ids,*decision.conflicting_evidence_ids}
    return float(bool(cited) and cited.issubset(evidence_ids))


class _Scripted:
    def __init__(self, plans, final): self.plans=deque(plans); self.final=final
    def plan(self,**kwargs): del kwargs; return self.plans.popleft()
    def finalize(self,**kwargs): del kwargs; return self.final


def _call(name,args):
    return PlannerDecision(decision_type="call_tool",current_focus="Collect evidence.",hypothesis_updates=[],tool_call=PlannerToolCall(name=name,arguments=args,expected_signal="Discriminating fact."),reason_summary="Bounded scripted protocol test.")


def _finish():
    return PlannerDecision(decision_type="finalize",current_focus="Synthesize.",hypothesis_updates=[],reason_summary="Evidence sufficient.")


def scripted_planner_for_scenario(scenario: SyntheticScenario) -> object:
    root=scenario.hidden_root_cause; plans=[]
    if root=="android_payment_regression": plans=[_call("slice_metrics",{"dimension":"platform"}),_call("list_recent_releases",{"hours":12,"platform":"android"})]
    elif root=="channel_mix_shift": plans=[_call("check_business_events",{"hours":12}),_call("slice_metrics",{"dimension":"channel"})]
    elif root in {"telemetry_loss","inventory_depletion"}: plans=[_call("check_business_events",{"hours":6})]
    plans.append(_finish())
    support=["ev_1","ev_2",*[f"ev_{i}" for i in range(3,3+len(plans)-1)]]
    final=FinalizerDecision(root_cause_code=root,conclusion=f"Synthetic evidence supports {root}.",confidence=.9,supporting_evidence_ids=support,conflicting_evidence_ids=[],rejected_hypotheses=["alternative"],recommended_action=scenario.recommended_action,verification_plan="Verify after the approved response.")
    return _Scripted(plans,final)
