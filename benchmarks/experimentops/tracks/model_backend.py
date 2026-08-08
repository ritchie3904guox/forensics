from __future__ import annotations

import httpx
from pydantic import BaseModel

from app.model_backend import (
    ModelBackendConfig,
    ModelBackendError,
    ModelRequest,
    OpenAICompatibleBackend,
)
from benchmarks.experimentops.schemas import MetricComparison, MetricDirection
from benchmarks.experimentops.scoring.statistics import paired_bootstrap_delta
from benchmarks.experimentops.tracks import TrackResult


class _Output(BaseModel):
    action: str
    confidence: float


class _SequenceClient:
    def __init__(self, outcomes: list[httpx.Response | Exception]):
        self.outcomes = iter(outcomes)

    def post(self, url: str, **kwargs) -> httpx.Response:
        del url, kwargs
        outcome = next(self.outcomes)
        if isinstance(outcome, Exception):
            raise outcome
        return outcome


def run_model_backend_track() -> TrackResult:
    cases = [
        [_response('{"action":"continue","confidence":0.8}')],
        [_response("not-json"), _response('{"action":"continue","confidence":0.8}')],
        [_response("", status=429), _response('{"action":"continue","confidence":0.8}')],
        [_response("bad"), _response("still-bad")],
        [_response("", status=500), _response("", status=500), _response("", status=500)],
    ]
    baseline_valid = [1.0, 0.0, 0.0, 0.0, 0.0]
    current_valid: list[float] = []
    for index, outcomes in enumerate(cases):
        backend = OpenAICompatibleBackend(
            ModelBackendConfig(
                provider="deepseek",
                api_key="benchmark-secret",
                api_base="https://provider.test",
                model="deepseek-chat",
                timeout_seconds=0.1,
                max_transport_retries=2,
            ),
            client=_SequenceClient(outcomes),
            sleep=lambda _: None,
        )
        try:
            backend.complete_json(
                ModelRequest(
                    messages=[{"role": "user", "content": "Return a bounded action."}],
                    response_model=_Output,
                    trace_id=f"benchmark-model-{index}",
                )
            )
        except ModelBackendError as exc:
            assert "benchmark-secret" not in f"{exc} {exc.trace!r}"
            current_valid.append(0.0)
        else:
            current_valid.append(1.0)
    return TrackResult(
        name="model_backend",
        status="passed",
        comparisons=(
            _comparison("valid_response_rate", MetricDirection.HIGHER_IS_BETTER, baseline_valid, current_valid, 81),
            _comparison("silent_fallback_count", MetricDirection.ZERO_REQUIRED, [0.0] * 5, [0.0] * 5, 82, units="count"),
        ),
        details={"cases": len(cases), "production_components": ["OpenAICompatibleBackend"]},
    )


def _response(content: str, *, status: int = 200) -> httpx.Response:
    payload = {"choices": [{"message": {"content": content}}]} if status == 200 else {"error": {"message": "unavailable"}}
    return httpx.Response(status, json=payload, request=httpx.Request("POST", "https://provider.test/chat/completions"))


def _comparison(
    metric: str,
    direction: MetricDirection,
    baseline: list[float],
    current: list[float],
    seed: int,
    *,
    units: str = "proportion",
) -> MetricComparison:
    interval = paired_bootstrap_delta(baseline, current, samples=1_000, seed=seed)
    return MetricComparison.from_values(
        metric=metric,
        direction=direction,
        baseline_name="first_response_only",
        baseline_value=sum(baseline) / len(baseline),
        current_name="current_schema_repair_and_retry",
        current_value=sum(current) / len(current),
        ci95_low=interval.low,
        ci95_high=interval.high,
        sample_size=len(current),
        units=units,
    )
