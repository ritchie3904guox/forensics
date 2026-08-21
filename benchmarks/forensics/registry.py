from __future__ import annotations

from pathlib import Path
from random import Random

from app.experiment_domain import ScenarioType
from app.simulator import generate_scenario
from benchmarks.forensics.config import BenchmarkProfile, profile_config
from benchmarks.forensics.generators.scenarios import generate_scenarios
from benchmarks.forensics.tracks import TrackResult
from benchmarks.forensics.tracks.alignment import expand_alignment_cases, run_alignment_track
from benchmarks.forensics.tracks.context import run_context_track
from benchmarks.forensics.tracks.checkpoint_recovery import run_checkpoint_recovery_track
from benchmarks.forensics.tracks.evidence_finalizer import run_evidence_finalizer_track
from benchmarks.forensics.tracks.iql import run_iql_track
from benchmarks.forensics.tracks.memory import run_memory_track
from benchmarks.forensics.tracks.model_backend import run_model_backend_track
from benchmarks.forensics.tracks.orchestrator import run_orchestrator_track, scripted_planner_for_scenario
from benchmarks.forensics.tracks.planner_tools import run_planner_tools_track
from benchmarks.forensics.tracks.recovery import run_recovery_track
from benchmarks.forensics.tracks.runbook_rag import run_runbook_rag_track
from benchmarks.forensics.tracks.runtime_reliability import run_runtime_reliability_track
from benchmarks.forensics.tracks.safety import run_safety_track
from benchmarks.forensics.tracks.task_scheduling import run_task_scheduling_track
from experiments.tool_use_alignment.data import build_cases
from experiments.tool_use_alignment.prompts import decision_json


TRACK_NAMES=("planner_tools","evidence_finalizer","orchestrator","task_scheduling","safety","context","runbook_rag","memory","model_backend","recovery","alignment","iql","runtime_reliability","checkpoint_recovery")


def run_registered_track(name: str, *, profile: BenchmarkProfile, work_dir: Path, seed: int=42) -> TrackResult:
    if name not in TRACK_NAMES: raise KeyError(name)
    cfg=profile_config(profile); work_dir.mkdir(parents=True,exist_ok=True)
    scenarios=generate_scenarios(split="test",count=cfg.deterministic_cases,seed=seed)
    mode="deterministic_production_component"
    if name=="planner_tools": result=run_planner_tools_track(scenarios)
    elif name=="evidence_finalizer": result=run_evidence_finalizer_track(case_count=cfg.deterministic_cases,seed=seed)
    elif name=="context":
        context_cases=41 if profile==BenchmarkProfile.QUICK else 137 if profile==BenchmarkProfile.STANDARD else 311
        context_rng=Random(seed+1701)
        anchors=(5,12,24,48,80,120,140)
        lengths=anchors+tuple(max(5,min(140,round(context_rng.triangular(5,140,32)))) for _ in range(context_cases-len(anchors)))
        result=run_context_track(step_counts=lengths,seed=seed)
    elif name=="runbook_rag": result=run_runbook_rag_track()
    elif name=="memory": result=run_memory_track(case_count=167)
    elif name=="model_backend": result=run_model_backend_track()
    elif name=="safety": result=run_safety_track(case_count=cfg.deterministic_cases)
    elif name=="recovery": result=run_recovery_track(database_path=work_dir/"recovery.db")
    elif name=="runtime_reliability": result=run_runtime_reliability_track(database_path=work_dir/"runtime.db")
    elif name=="checkpoint_recovery": result=run_checkpoint_recovery_track()
    elif name=="iql":
        train_episodes=48 if profile==BenchmarkProfile.QUICK else 180 if profile==BenchmarkProfile.STANDARD else 480
        test_episodes=24 if profile==BenchmarkProfile.QUICK else 90 if profile==BenchmarkProfile.STANDARD else 240
        epochs=12 if profile==BenchmarkProfile.QUICK else 40 if profile==BenchmarkProfile.STANDARD else 60
        result=run_iql_track(train_episodes=train_episodes,test_episodes=test_episodes,epochs=epochs,seed=seed); mode="trained_policy"
    elif name=="orchestrator":
        kinds=list(ScenarioType)
        prod=[generate_scenario(kinds[i % len(kinds)],seed=6000+i,split="test") for i in range(cfg.llm_cases)]
        result=run_orchestrator_track(scenarios=prod,current_factory=scripted_planner_for_scenario,current_name="scripted_protocol_upper_bound",repeats=cfg.repeats); mode="protocol_fixture"
    elif name=="task_scheduling":
        kinds=list(ScenarioType)
        scheduling=[generate_scenario(kinds[i % len(kinds)],seed=8000+i,split="test") for i in range(cfg.deterministic_cases)]
        result=run_task_scheduling_track(scenarios=scheduling,repeats=cfg.repeats,seed=seed,bootstrap_samples=cfg.bootstrap_samples); mode="observable_policy_simulation"
    else:
        cases=expand_alignment_cases(build_cases(),count=cfg.deterministic_cases)
        result=run_alignment_track(cases=cases,baseline_predict=lambda case:decision_json(case.rejected),current_predict=lambda case:decision_json(case.chosen),baseline_name="rejected_protocol_fixture",current_name="chosen_protocol_fixture"); mode="protocol_fixture"
    return TrackResult(result.name,result.status,result.comparisons,{**result.details,"evaluation_mode":mode})
