from __future__ import annotations

import argparse
from datetime import UTC, datetime
import json
from pathlib import Path

from benchmarks.experimentops.artifacts import ArtifactStore
from benchmarks.experimentops.config import BenchmarkProfile, profile_config
from benchmarks.experimentops.generators.scenarios import generate_scenarios
from benchmarks.experimentops.registry import TRACK_NAMES, run_registered_track
from benchmarks.experimentops.reporting.markdown import render_markdown_report
from benchmarks.experimentops.schemas import MetricComparison


def main(argv: list[str] | None=None) -> int:
    parser=argparse.ArgumentParser(prog="experimentops-benchmark"); sub=parser.add_subparsers(dest="command",required=True)
    generate=sub.add_parser("generate"); _common(generate); generate.add_argument("--profile",choices=[p.value for p in BenchmarkProfile],default="standard")
    run=sub.add_parser("run"); _common(run); run.add_argument("--profile",choices=[p.value for p in BenchmarkProfile],default="standard"); run.add_argument("--all",action="store_true"); run.add_argument("--track")
    report=sub.add_parser("report"); _common(report)
    args=parser.parse_args(argv); root=Path(args.artifact_root); run_id=args.run_id or datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ"); store=ArtifactStore(root,run_id)
    if args.command=="generate":
        cfg=profile_config(args.profile); rows=[item.model_dump(mode="json") for item in generate_scenarios(split="test",count=cfg.deterministic_cases,seed=42)]; store.write_json("scenarios.json",rows); return 0
    if args.command=="report": return _report(store)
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
