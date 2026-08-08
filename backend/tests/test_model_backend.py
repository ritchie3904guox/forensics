from __future__ import annotations

from collections.abc import Callable

import httpx
import pytest
from pydantic import BaseModel

from app.model_backend import (
    ModelBackendConfig,
    ModelConfigurationError,
    ModelRequest,
    ModelStructureError,
    ModelTransportError,
    OpenAICompatibleBackend,
    ProviderRegistry,
)


class ExampleOutput(BaseModel):
    action: str
    confidence: float


class SequenceClient:
    def __init__(self, outcomes: list[httpx.Response | Exception]):
        self.outcomes = iter(outcomes)
        self.requests: list[dict] = []

    def post(self, url: str, **kwargs) -> httpx.Response:
        self.requests.append({"url": url, **kwargs})
        outcome = next(self.outcomes)
        if isinstance(outcome, Exception):
            raise outcome
        return outcome


def completion_response(content: str, *, status_code: int = 200, request_id: str = "req_test") -> httpx.Response:
    return httpx.Response(
        status_code,
        headers={"x-request-id": request_id},
        json={"choices": [{"message": {"content": content}}]},
        request=httpx.Request("POST", "https://provider.test/chat/completions"),
    )


def error_response(status_code: int) -> httpx.Response:
    return httpx.Response(
        status_code,
        json={"error": {"message": "upstream unavailable"}},
        request=httpx.Request("POST", "https://provider.test/chat/completions"),
    )


def make_backend(
    outcomes: list[httpx.Response | Exception],
    *,
    sleep: Callable[[float], None] = lambda _: None,
) -> tuple[OpenAICompatibleBackend, SequenceClient]:
    client = SequenceClient(outcomes)
    backend = OpenAICompatibleBackend(
        ModelBackendConfig(
            provider="deepseek",
            api_key="secret-test-key",
            api_base="https://provider.test",
            model="deepseek-chat",
            timeout_seconds=0.1,
            max_transport_retries=2,
        ),
        client=client,
        sleep=sleep,
    )
    return backend, client


def request() -> ModelRequest[ExampleOutput]:
    return ModelRequest(
        messages=[{"role": "user", "content": "Return the next bounded action."}],
        response_model=ExampleOutput,
        trace_id="trace_model_test",
    )


def test_json_object_provider_receives_the_required_response_schema() -> None:
    backend, client = make_backend(
        [completion_response('{"action":"continue","confidence":0.7}')]
    )

    backend.complete_json(request())

    message_text = "\n".join(
        message["content"] for message in client.requests[0]["json"]["messages"]
    )
    assert "Required response JSON Schema" in message_text
    assert '"action"' in message_text
    assert '"confidence"' in message_text


@pytest.mark.parametrize(
    "outcome",
    [
        httpx.ConnectTimeout("connection timed out"),
        error_response(429),
        error_response(503),
    ],
)
def test_transport_failures_retry_twice_then_raise(outcome: httpx.Response | Exception) -> None:
    backend, client = make_backend([outcome, outcome, outcome])

    with pytest.raises(ModelTransportError) as exc_info:
        backend.complete_json(request())

    assert len(client.requests) == 3
    assert exc_info.value.trace.attempt_count == 3
    assert exc_info.value.trace.error_type == "transport"


def test_retryable_status_can_succeed_on_final_attempt() -> None:
    backend, client = make_backend(
        [
            error_response(429),
            error_response(503),
            completion_response('{"action":"continue","confidence":0.7}'),
        ]
    )

    response = backend.complete_json(request())

    assert response.output.action == "continue"
    assert response.trace.attempt_count == 3
    assert len(client.requests) == 3


def test_invalid_json_gets_one_structured_repair_attempt() -> None:
    backend, client = make_backend(
        [
            completion_response("not-json", request_id="req_invalid"),
            completion_response('{"action":"escalate","confidence":0.2}', request_id="req_repair"),
        ]
    )

    response = backend.complete_json(request())

    assert response.output.action == "escalate"
    assert response.trace.repair_attempted is True
    assert response.trace.request_ids == ("req_invalid", "req_repair")
    assert len(client.requests) == 2
    assert "corrected JSON" in client.requests[1]["json"]["messages"][-1]["content"]


def test_second_invalid_json_enters_structure_error_without_more_repairs() -> None:
    backend, client = make_backend([completion_response("bad"), completion_response("still bad")])

    with pytest.raises(ModelStructureError) as exc_info:
        backend.complete_json(request())

    assert len(client.requests) == 2
    assert exc_info.value.trace.repair_attempted is True
    assert exc_info.value.trace.error_type == "structure"


def test_invalid_response_envelope_uses_the_same_single_repair_path() -> None:
    invalid_envelope = httpx.Response(
        200,
        json={"choices": []},
        request=httpx.Request("POST", "https://provider.test/chat/completions"),
    )
    backend, client = make_backend(
        [invalid_envelope, completion_response('{"action":"continue","confidence":0.6}')]
    )

    response = backend.complete_json(request())

    assert response.output.action == "continue"
    assert response.trace.repair_attempted is True
    assert len(client.requests) == 2


def test_registry_rejects_unknown_provider_and_deepseek_model() -> None:
    registry = ProviderRegistry.with_defaults()

    with pytest.raises(ModelConfigurationError):
        registry.resolve(
            ModelBackendConfig(
                provider="unknown-provider",
                api_key="test-key",
                api_base="https://provider.test",
                model="model-a",
            )
        )
    with pytest.raises(ModelConfigurationError):
        registry.resolve(
            ModelBackendConfig(
                provider="deepseek",
                api_key="test-key",
                api_base="https://api.deepseek.com",
                model="unknown-deepseek-model",
            )
        )


def test_error_trace_excludes_api_key_prompt_and_response_body() -> None:
    secret_prompt = "prompt-that-must-not-be-traced"
    backend, _ = make_backend([error_response(500), error_response(500), error_response(500)])
    model_request = ModelRequest(
        messages=[{"role": "user", "content": secret_prompt}],
        response_model=ExampleOutput,
        trace_id="trace_redaction_test",
    )

    with pytest.raises(ModelTransportError) as exc_info:
        backend.complete_json(model_request)

    rendered = f"{exc_info.value} {exc_info.value.trace!r}"
    assert "secret-test-key" not in rendered
    assert secret_prompt not in rendered
    assert "upstream unavailable" not in rendered
    assert exc_info.value.trace.provider == "deepseek"
    assert exc_info.value.trace.model == "deepseek-chat"
