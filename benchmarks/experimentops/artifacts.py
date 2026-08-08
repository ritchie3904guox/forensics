from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from benchmarks.experimentops.schemas import CaseResult


class ArtifactStore:
    def __init__(self, root: Path | str, run_id: str):
        self.run_dir = Path(root) / run_id
        self.run_dir.mkdir(parents=True, exist_ok=True)
        self.results_path = self.run_dir / "results.jsonl"

    def completed_keys(self) -> set[tuple[str, str]]:
        if not self.results_path.exists():
            return set()
        keys: set[tuple[str, str]] = set()
        with self.results_path.open("r", encoding="utf-8") as handle:
            for line in handle:
                if not line.strip():
                    continue
                payload = json.loads(line)
                keys.add((str(payload["case_id"]), str(payload["system_name"])))
        return keys

    def append_result(self, result: CaseResult) -> bool:
        key = (result.case_id, result.system_name)
        if key in self.completed_keys():
            return False
        payload = _sanitize(result.model_dump(mode="json"))
        with self.results_path.open("a", encoding="utf-8", newline="\n") as handle:
            handle.write(json.dumps(payload, ensure_ascii=False, sort_keys=True) + "\n")
        return True

    def write_json(self, filename: str, payload: Any) -> Path:
        if Path(filename).name != filename:
            raise ValueError("Artifact filename must not contain a directory")
        target = self.run_dir / filename
        temporary = self.run_dir / f"{filename}.tmp"
        temporary.write_text(
            json.dumps(_sanitize(payload), ensure_ascii=False, indent=2, sort_keys=True),
            encoding="utf-8",
        )
        temporary.replace(target)
        return target


def _sanitize(value: Any) -> Any:
    if isinstance(value, dict):
        sanitized: dict[str, Any] = {}
        for key, item in value.items():
            normalized = str(key).lower()
            if any(token in normalized for token in ("api_key", "secret", "password", "authorization", "access_token")):
                sanitized[key] = "[REDACTED]"
            elif normalized in {"full_prompt", "chain_of_thought", "hidden_root_cause", "oracle"}:
                sanitized[key] = "[REDACTED]"
            else:
                sanitized[key] = _sanitize(item)
        return sanitized
    if isinstance(value, list):
        return [_sanitize(item) for item in value]
    return value
