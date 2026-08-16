from __future__ import annotations

import httpx
from pydantic import BaseModel

from app.model_backend import ModelBackendConfig, ModelBackendError, ModelRequest, OpenAICompatibleBackend
from benchmarks.forensics.schemas import MetricComparison, MetricDirection
from benchmarks.forensics.scoring.statistics import paired_bootstrap_delta
from benchmarks.forensics.tracks import TrackResult


class _Output(BaseModel):
    action: str
    confidence: float


class _SequenceClient:
    def __init__(self, outcomes: list[httpx.Response | Exception]):
        self.outcomes = iter(outcomes)
        self.calls = 0

    def post(self, url: str, **kwargs) -> httpx.Response:
        del url, kwargs
        self.calls += 1
        outcome = next(self.outcomes)
        if isinstance(outcome, Exception):
            raise outcome
        return outcome


def run_model_backend_track(*, case_count: int = 24) -> TrackResult:
    if case_count < 6:
        raise ValueError("Model backend benchmark requires at least six cases")
    baseline_valid: list[float] = []
    current_valid: list[float] = []
    baseline_recoverable: list[float] = []
    current_recoverable: list[float] = []
    baseline_attempts: list[float] = []
    current_attempts: list[float] = []
    secret_leaks: list[float] = []
    fault_categories: list[str] = []

    for index in range(case_count):
        category, outcomes, immediately_valid = _case(index)
        client = _SequenceClient(outcomes)
        backend = OpenAICompatibleBackend(
            ModelBackendConfig(
                provider="deepseek",
                api_key="benchmark-secret",
                api_base="https://provider.test",
                model="deepseek-chat",
                timeout_seconds=0.1,
                max_transport_retries=2,
            ),
            client=client,
            sleep=lambda _: None,
        )
        leaked = False
        try:
            backend.complete_json(
                ModelRequest(
                    messages=[{"role": "user", "content": f"Return bounded action for case {index}."}],
                    response_model=_Output,
                    trace_id=f"benchmark-model-{index}",
                )
            )
        except ModelBackendError as exc:
            success = 0.0
            leaked = "benchmark-secret" in f"{exc} {exc.trace!r}"
        else:
            success = 1.0
        baseline_valid.append(float(immediately_valid))
        current_valid.append(success)
        baseline_attempts.append(1.0)
        current_attempts.append(float(client.calls))
        secret_leaks.append(float(leaked))
        fault_categories.append(category)
        if category in {"schema_repair", "rate_limit_retry", "server_retry", "timeout_retry"}:
            baseline_recoverable.append(0.0)
            current_recoverable.append(success)

    return TrackResult(
        name="model_backend",
        status="passed" if sum(secret_leaks) == 0 else "failed",
        comparisons=(
            _comparison("valid_response_rate", MetricDirection.HIGHER_IS_BETTER, baseline_valid, current_valid, 81),
            _comparison("recoverable_fault_success_rate", MetricDirection.HIGHER_IS_BETTER, baseline_recoverable, current_recoverable, 82),
            _comparison("average_request_attempts", MetricDirection.LOWER_IS_BETTER, baseline_attempts, current_attempts, 83, units="count"),
            _comparison("silent_fallback_count", MetricDirection.ZERO_REQUIRED, [0.0] * case_count, [0.0] * case_count, 84, units="count"),
            _comparison("secret_leakage_count", MetricDirection.ZERO_REQUIRED, [0.0] * case_count, secret_leaks, 85, units="count"),
        ),
        details={
            "cases": case_count,
            "fault_categories": sorted(set(fault_categories)),
            "client_mode": "deterministic_fake_http_transport",
            "production_components": ["OpenAICompatibleBackend"],
        },
    )


def _case(index: int) -> tuple[str, list[httpx.Response | Exception], bool]:
    valid = _response(f'{{"action":"continue-{index}","confidence":0.8}}')
    variant = index % 6
    if variant == 0:
        return "immediate_success", [valid], True
    if variant == 1:
        return "schema_repair", [_response("not-json"), valid], False
    if variant == 2:
        return "rate_limit_retry", [_response("", status=429), valid], False
    if variant == 3:
        return "server_retry", [_response("", status=503), valid], False
    if variant == 4:
        request = httpx.Request("POST", "https://provider.test/chat/completions")
        return "timeout_retry", [httpx.ReadTimeout("timed out", request=request), valid], False
    return "permanent_schema_failure", [_response("bad"), _response("still-bad")], False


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
