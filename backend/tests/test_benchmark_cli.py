import json

from benchmarks.forensics.cli import main
from benchmarks.forensics.registry import TRACK_NAMES


def test_cli_runs_quick_suite_and_generates_report(tmp_path) -> None:
    assert main(["run", "--profile", "quick", "--all", "--run-id", "cli-test", "--artifact-root", str(tmp_path)]) == 0
    run_dir=tmp_path/"cli-test"
    payload=json.loads((run_dir/"comparisons.json").read_text(encoding="utf-8"))
    assert len(payload["tracks"]) == len(TRACK_NAMES)
    assert all("status" in item for item in payload["tracks"].values())
    assert main(["report", "--run-id", "cli-test", "--artifact-root", str(tmp_path)]) == 0
    report=(run_dir/"report.md").read_text(encoding="utf-8")
    assert "Absolute delta" in report
    assert "protocol_fixture" in report


def test_cli_rejects_unknown_track(tmp_path) -> None:
    assert main(["run", "--profile", "quick", "--track", "missing", "--run-id", "bad", "--artifact-root", str(tmp_path)]) == 2
