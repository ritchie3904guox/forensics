from __future__ import annotations

from pathlib import Path

from app.experiment_domain import ScenarioType
from app.simulator import generate_scenario
from benchmarks.experimentops.config import BenchmarkProfile, profile_config
from benchmarks.experimentops.generators.scenarios import generate_scenarios
from benchmarks.experimentops.tracks import TrackResult
from benchmarks.experimentops.tracks.alignment import run_alignment_track
from benchmarks.experimentops.tracks.context import run_context_track
from benchmarks.experimentops.tracks.evidence_finalizer import run_evidence_finalizer_track
from benchmarks.experimentops.tracks.iql import run_iql_track
from benchmarks.experimentops.tracks.memory import run_memory_track
from benchmarks.experimentops.tracks.model_backend import run_model_backend_track
from benchmarks.experimentops.tracks.orchestrator import run_orchestrator_track, scripted_planner_for_scenario
from benchmarks.experimentops.tracks.planner_tools import run_planner_tools_track
from benchmarks.experimentops.tracks.recovery import run_recovery_track
from benchmarks.experimentops.tracks.runbook_rag import run_runbook_rag_track
from benchmarks.experimentops.tracks.runtime_reliability import run_runtime_reliability_track
from benchmarks.experimentops.tracks.safety import run_safety_track
from experiments.tool_use_alignment.data import build_cases
from experiments.tool_use_alignment.prompts import decision_json


TRACK_NAMES=("planner_tools","evidence_finalizer","orchestrator","safety","context","runbook_rag","memory","model_backend","recovery","alignment","iql","runtime_reliability")


def run_registered_track(name: str, *, profile: BenchmarkProfile, work_dir: Path, seed: int=42) -> TrackResult:
    if name not in TRACK_NAMES: raise KeyError(name)
    cfg=profile_config(profile); work_dir.mkdir(parents=True,exist_ok=True)
    scenarios=generate_scenarios(split="test",count=cfg.deterministic_cases,seed=seed)
    mode="deterministic_production_component"
    if name=="planner_tools": result=run_planner_tools_track(scenarios)
    elif name=="evidence_finalizer": result=run_evidence_finalizer_track(case_count=cfg.deterministic_cases,seed=seed)
    elif name=="context": result=run_context_track(step_counts=(10,30,60,100),seed=seed)
    elif name=="runbook_rag": result=run_runbook_rag_track()
    elif name=="memory": result=run_memory_track(case_count=max(12,cfg.deterministic_cases))
    elif name=="model_backend": result=run_model_backend_track()
    elif name=="safety": result=run_safety_track(case_count=cfg.deterministic_cases)
    elif name=="recovery": result=run_recovery_track(database_path=work_dir/"recovery.db")
    elif name=="runtime_reliability": result=run_runtime_reliability_track(database_path=work_dir/"runtime.db")
    elif name=="iql":
        result=run_iql_track(train_episodes=24 if profile==BenchmarkProfile.QUICK else 60,test_episodes=12 if profile==BenchmarkProfile.QUICK else 30,epochs=12 if profile==BenchmarkProfile.QUICK else 40,seed=seed); mode="trained_policy"
    elif name=="orchestrator":
        prod=[generate_scenario(kind,seed=6000+i,split="test") for i,kind in enumerate(ScenarioType)]
        result=run_orchestrator_track(scenarios=prod,current_factory=scripted_planner_for_scenario,current_name="scripted_protocol_upper_bound",repeats=cfg.repeats); mode="protocol_fixture"
    else:
        cases=build_cases(); result=run_alignment_track(cases=cases,baseline_predict=lambda case:decision_json(case.rejected),current_predict=lambda case:decision_json(case.chosen),baseline_name="rejected_protocol_fixture",current_name="chosen_protocol_fixture"); mode="protocol_fixture"
    return TrackResult(result.name,result.status,result.comparisons,{**result.details,"evaluation_mode":mode})
