from pathlib import Path


def test_production_runtime_does_not_import_benchmark_or_oracle() -> None:
    root=Path(__file__).resolve().parents[1]/"app"
    offenders=[]
    for path in root.rglob("*.py"):
        text=path.read_text(encoding="utf-8")
        if "from benchmarks" in text or "import benchmarks" in text or "OracleLabel" in text:
            offenders.append(path.name)
    assert offenders == []
