from __future__ import annotations

import argparse
from datetime import UTC, datetime
import json
import os
from pathlib import Path

from benchmarks.forensics.artifacts import ArtifactStore
from benchmarks.forensics.config import BenchmarkProfile, profile_config
from benchmarks.forensics.generators.scenarios import generate_scenarios
from benchmarks.forensics.registry import TRACK_NAMES, run_registered_track
from benchmarks.forensics.reporting.markdown import render_markdown_report
from benchmarks.forensics.schemas import MetricComparison


def main(argv: list[str] | None=None) -> int:
    parser=argparse.ArgumentParser(prog="forensics-benchmark"); sub=parser.add_subparsers(dest="command",required=True)
    generate=sub.add_parser("generate"); _common(generate); generate.add_argument("--profile",choices=[p.value for p in BenchmarkProfile],default="standard")
    run=sub.add_parser("run"); _common(run); run.add_argument("--profile",choices=[p.value for p in BenchmarkProfile],default="standard"); run.add_argument("--all",action="store_true"); run.add_argument("--track")
    live=sub.add_parser("run-live-orchestrator"); _common(live); live.add_argument("--profile",choices=[p.value for p in BenchmarkProfile],default="standard"); live.add_argument("--env-file",type=Path,default=Path(".env")); live.add_argument("--model"); live.add_argument("--timeout-seconds",type=float,default=60.0)
    rag=sub.add_parser("run-live-rag"); _common(rag); rag.add_argument("--profile",choices=[p.value for p in BenchmarkProfile],default="standard"); rag.add_argument("--qdrant-url",default="http://127.0.0.1:6333"); rag.add_argument("--model",default="BAAI/bge-m3"); rag.add_argument("--dimension",type=int,default=1024); rag.add_argument("--model-dir",type=Path,default=Path("artifacts/models")); rag.add_argument("--device",default="cpu"); rag.add_argument("--reranker-model",default="BAAI/bge-reranker-base"); rag.add_argument("--reranker-model-dir",type=Path,default=Path("artifacts/models")); rag.add_argument("--reranker-device",default="cpu"); rag.add_argument("--reranker-batch-size",type=int,default=2); rag.add_argument("--reranker-max-length",type=int,default=1024); rag.add_argument("--rerank-top-k",type=int,default=3); rag.add_argument("--rerank-min-margin",type=float,default=0.0)
    alignment=sub.add_parser("run-live-alignment"); _common(alignment); alignment.add_argument("--profile",choices=[p.value for p in BenchmarkProfile],default="standard"); alignment.add_argument("--model",type=Path,required=True); alignment.add_argument("--sft-adapter",type=Path,required=True); alignment.add_argument("--dpo-adapter",type=Path,required=True); alignment.add_argument("--max-new-tokens",type=int,default=256)
    report=sub.add_parser("report"); _common(report)
    args=parser.parse_args(argv); root=Path(args.artifact_root); run_id=args.run_id or datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ"); store=ArtifactStore(root,run_id)
    if args.command=="generate":
        cfg=profile_config(args.profile); rows=[item.model_dump(mode="json") for item in generate_scenarios(split="test",count=cfg.deterministic_cases,seed=42)]; store.write_json("scenarios.json",rows); return 0
    if args.command=="report": return _report(store)
    if args.command=="run-live-orchestrator": return _run_live_orchestrator(store,args,run_id)
    if args.command=="run-live-rag": return _run_live_rag(store,args,run_id)
    if args.command=="run-live-alignment": return _run_live_alignment(store,args,run_id)
    names=list(TRACK_NAMES) if args.all else [args.track] if args.track else []
    if not names or any(name not in TRACK_NAMES for name in names): return 2
    tracks={}
    for name in names:
        try:
            result=run_registered_track(name,profile=BenchmarkProfile(args.profile),work_dir=store.run_dir/"work"/name)
            tracks[name]={"status":result.status,"details":result.details,"comparisons":[item.model_dump(mode="json") for item in result.comparisons]}
        except Exception as exc:
            tracks[name]={"status":f"error: {type(exc).__name__}: {str(exc)[:300]}","details":{},"comparisons":[]}
    store.write_json("comparisons.json",{"run_id":run_id,"profile":args.profile,"tracks":tracks}); return 0


def _common(parser):
    parser.add_argument("--run-id"); parser.add_argument("--artifact-root",default="artifacts/benchmarks")


def _run_live_orchestrator(store: ArtifactStore, args: argparse.Namespace, run_id: str) -> int:
    from app.adaptive_orchestrator import ModelPlannerFinalizer
    from app.experiment_domain import ScenarioType
    from app.model_backend import ModelBackendConfig, OpenAICompatibleBackend
    from app.simulator import generate_scenario
    from benchmarks.forensics.tracks.orchestrator import run_orchestrator_track

    _load_env_file(args.env_file)
    provider=os.getenv("LLM_PROVIDER","deepseek"); api_base=os.getenv("LLM_API_BASE","https://api.deepseek.com")
    model=args.model or os.getenv("LLM_MODEL","deepseek-chat"); api_key=os.getenv("LLM_API_KEY","")
    backend=OpenAICompatibleBackend(ModelBackendConfig(provider=provider,api_key=api_key,api_base=api_base,model=model,timeout_seconds=args.timeout_seconds,max_transport_retries=2))
    cfg=profile_config(args.profile)
    scenarios=[generate_scenario(kind,seed=7000+i,split="test") for i,kind in enumerate(ScenarioType)]
    result=run_orchestrator_track(scenarios=scenarios,current_factory=lambda scenario: ModelPlannerFinalizer(backend),current_name=f"{provider}:{model}",repeats=cfg.repeats)
    path=store.run_dir/"comparisons.json"
    payload=json.loads(path.read_text(encoding="utf-8")) if path.exists() else {"run_id":run_id,"profile":args.profile,"tracks":{}}
    payload["tracks"]["orchestrator"]={
        "status":result.status,
        "details":{**result.details,"evaluation_mode":"live_model","provider":provider,"model":model},
        "comparisons":[item.model_dump(mode="json") for item in result.comparisons],
    }
    store.write_json("comparisons.json",payload)
    return 0


def _load_env_file(path: Path) -> None:
    if not path.exists():
        raise FileNotFoundError(path)
    for raw_line in path.read_text(encoding="utf-8-sig").splitlines():
        line=raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key,value=line.split("=",1)
        key=key.strip(); value=value.strip().strip('"').strip("'")
        if key:
            os.environ.setdefault(key,value)


def _run_live_rag(store: ArtifactStore, args: argparse.Namespace, run_id: str) -> int:
    from qdrant_client import QdrantClient
    from benchmarks.forensics.tracks.runbook_rag import LiveBgeM3Encoder, LiveBgeReranker, run_runbook_rag_track

    encoder=LiveBgeM3Encoder(model_name=args.model,dimension=args.dimension,model_dir=args.model_dir,device=args.device)
    reranker=LiveBgeReranker(model_name=args.reranker_model,model_dir=args.reranker_model_dir,device=args.reranker_device,batch_size=args.reranker_batch_size,max_length=args.reranker_max_length)
    result=run_runbook_rag_track(client=QdrantClient(url=args.qdrant_url,timeout=30.0),encoder=encoder,reranker=reranker,alias=f"benchmark_runbooks_{run_id.replace('-','_')}",validate_payload_indexes=True,rerank_top_k=args.rerank_top_k,rerank_min_margin=args.rerank_min_margin)
    path=store.run_dir/"comparisons.json"
    payload=json.loads(path.read_text(encoding="utf-8")) if path.exists() else {"run_id":run_id,"profile":args.profile,"tracks":{}}
    payload["tracks"]["runbook_rag"]={
        "status":result.status,
        "details":{**result.details,"evaluation_mode":"live_bge_m3_and_bge_reranker","qdrant_url":args.qdrant_url,"model":args.model,"device":args.device,"reranker_model":args.reranker_model,"reranker_device":args.reranker_device},
        "comparisons":[item.model_dump(mode="json") for item in result.comparisons],
    }
    store.write_json("comparisons.json",payload)
    return 0


def _run_live_alignment(store: ArtifactStore, args: argparse.Namespace, run_id: str) -> int:
    import gc
    from experiments.tool_use_alignment.data import build_cases, split_cases
    from experiments.tool_use_alignment.training_utils import generate_completion, load_model_for_inference, load_tokenizer
    from benchmarks.forensics.tracks.alignment import run_alignment_track

    _,cases=split_cases(build_cases(),seed=42,train_ratio=.75)
    tokenizer=load_tokenizer(str(args.model)); predictions={}
    for name,adapter in (("base",None),("sft",args.sft_adapter),("sft_dpo",args.dpo_adapter)):
        model=load_model_for_inference(str(args.model),adapter)
        predictions[name]={case.case_id:generate_completion(model,tokenizer,case.prompt,max_new_tokens=args.max_new_tokens) for case in cases}
        del model; gc.collect()
    predict=lambda name: lambda case: predictions[name][case.case_id]
    sft_result=run_alignment_track(cases=cases,baseline_predict=predict("base"),current_predict=predict("sft"),baseline_name="qwen3_0.6b_base",current_name="qwen3_0.6b_sft")
    result=run_alignment_track(cases=cases,baseline_predict=predict("base"),current_predict=predict("sft_dpo"),baseline_name="qwen3_0.6b_base",current_name="qwen3_0.6b_sft_dpo")
    path=store.run_dir/"comparisons.json"
    payload=json.loads(path.read_text(encoding="utf-8")) if path.exists() else {"run_id":run_id,"profile":args.profile,"tracks":{}}
    payload["tracks"]["alignment"]={
        "status":result.status,
        "details":{**result.details,"evaluation_mode":"trained_model","model":str(args.model),"train_cases":4,"eval_cases":len(cases),"sft_steps":4,"dpo_steps":4,"max_new_tokens":args.max_new_tokens,"intermediate_sft_comparisons":[item.model_dump(mode="json") for item in sft_result.comparisons]},
        "comparisons":[item.model_dump(mode="json") for item in result.comparisons],
    }
    store.write_json("comparisons.json",payload)
    return 0


def _report(store: ArtifactStore) -> int:
    path=store.run_dir/"comparisons.json"
    if not path.exists(): return 2
    payload=json.loads(path.read_text(encoding="utf-8")); comparisons={}; statuses={}
    for name,item in payload["tracks"].items():
        comparisons[name]=[MetricComparison.model_validate(row) for row in item["comparisons"]]
        mode=item.get("details",{}).get("evaluation_mode","unknown"); statuses[name]=f"{item['status']} ({mode})"
    text=render_markdown_report(run_id=payload["run_id"],comparisons_by_track=comparisons,track_statuses=statuses,limitations=["Synthetic data does not prove production accuracy.","protocol_fixture results are pipeline checks, not current model capability results."])
    (store.run_dir/"report.md").write_text(text,encoding="utf-8"); return 0


if __name__=="__main__": raise SystemExit(main())
