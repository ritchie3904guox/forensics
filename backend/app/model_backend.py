from __future__ import annotations

import json
from dataclasses import dataclass, field
from time import sleep as default_sleep
from typing import Any, Callable, Generic, Protocol, TypeVar

import httpx
from pydantic import BaseModel, ValidationError


OutputT = TypeVar("OutputT", bound=BaseModel)


@dataclass(frozen=True)
class ModelBackendConfig:
    provider: str = "deepseek"
    api_key: str = field(default="", repr=False)
    api_base: str = "https://api.deepseek.com"
    model: str = "deepseek-chat"
    timeout_seconds: float = 20.0
    max_transport_retries: int = 2


@dataclass(frozen=True)
class ProviderProfile:
    name: str
    default_api_base: str
    known_models: frozenset[str] | None
    structured_output_mode: str = "json_object"

    def accepts_model(self, model: str) -> bool:
        return self.known_models is None or model in self.known_models


class DeepSeekProfile(ProviderProfile):
    def __init__(self) -> None:
        super().__init__(
            name="deepseek",
            default_api_base="https://api.deepseek.com",
            known_models=frozenset({"deepseek-chat", "deepseek-reasoner"}),
        )


class OpenAICompatibleProfile(ProviderProfile):
    def __init__(self) -> None:
        super().__init__(
            name="openai-compatible",
            default_api_base="",
            known_models=None,
        )


class ModelConfigurationError(ValueError):
    pass


class ProviderRegistry:
    def __init__(self) -> None:
        self._profiles: dict[str, ProviderProfile] = {}

    @classmethod
    def with_defaults(cls) -> ProviderRegistry:
        registry = cls()
        registry.register(DeepSeekProfile())
        registry.register(OpenAICompatibleProfile())
        return registry

    def register(self, profile: ProviderProfile) -> None:
        if not profile.name:
            raise ModelConfigurationError("Provider profile name is required")
        self._profiles[profile.name] = profile

    def resolve(self, config: ModelBackendConfig) -> ProviderProfile:
        if not config.provider:
            raise ModelConfigurationError("LLM provider is not configured")
        profile = self._profiles.get(config.provider)
        if profile is None:
            raise ModelConfigurationError(f"Unknown LLM provider: {config.provider}")
        if not config.api_key:
            raise ModelConfigurationError("LLM API key is not configured")
        if not config.api_base:
            raise ModelConfigurationError("LLM API base is not configured")
        if not config.model:
            raise ModelConfigurationError("LLM model is not configured")
        if not profile.accepts_model(config.model):
            raise ModelConfigurationError(
                f"Unknown model {config.model!r} for provider {config.provider!r}"
            )
        if config.timeout_seconds <= 0:
            raise ModelConfigurationError("LLM timeout must be positive")
        if config.max_transport_retries < 0:
            raise ModelConfigurationError("LLM transport retries cannot be negative")
        return profile


@dataclass(frozen=True)
class ModelRequest(Generic[OutputT]):
    messages: list[dict[str, str]]
    response_model: type[OutputT]
    trace_id: str


@dataclass(frozen=True)
class ModelTrace:
    trace_id: str
    provider: str
    model: str
    attempt_count: int
    request_ids: tuple[str, ...] = ()
    repair_attempted: bool = False
    error_type: str = ""


@dataclass(frozen=True)
class ModelResponse(Generic[OutputT]):
    output: OutputT
    usage: dict[str, int]
    trace: ModelTrace


class ModelBackendError(RuntimeError):
    def __init__(self, message: str, *, trace: ModelTrace):
        super().__init__(message)
        self.trace = trace


class ModelTransportError(ModelBackendError):
    pass


class ModelStructureError(ModelBackendError):
    pass


class ModelBackend(Protocol):
    def complete_json(self, request: ModelRequest[OutputT]) -> ModelResponse[OutputT]: ...


@dataclass(frozen=True)
class _TransportResult:
    response: Any
    attempt_count: int
    request_ids: tuple[str, ...]


class OpenAICompatibleBackend:
    def __init__(
        self,
        config: ModelBackendConfig,
        *,
        registry: ProviderRegistry | None = None,
        client: Any | None = None,
        sleep: Callable[[float], None] = default_sleep,
    ):
        self.config = config
        self.registry = registry or ProviderRegistry.with_defaults()
        self.profile = self.registry.resolve(config)
        self.client = client or httpx.Client(timeout=config.timeout_seconds)
        self.sleep = sleep

    def complete_json(self, request: ModelRequest[OutputT]) -> ModelResponse[OutputT]:
        schema = json.dumps(
            request.response_model.model_json_schema(),
            ensure_ascii=False,
            separators=(",", ":"),
        )
        messages = [
            {
                "role": "system",
                "content": (
                    "Return one JSON object that validates against the following schema. "
                    "Do not use Markdown fences or add fields outside the schema. "
                    f"Required response JSON Schema: {schema}"
                ),
            },
            *(dict(message) for message in request.messages),
        ]
        response_format = self._response_format(request.response_model)
        first = self._post(
            messages=messages,
            response_format=response_format,
            trace_id=request.trace_id,
            attempt_offset=0,
            request_ids=(),
            repair_attempted=False,
        )
        content = ""
        try:
            content = self._extract_content(first.response)
            output = request.response_model.model_validate_json(content)
        except (TypeError, ValueError, ValidationError):
            repair_messages = [
                *messages,
                {"role": "assistant", "content": content[:8_000]},
                {
                    "role": "user",
                    "content": (
                        "Return corrected JSON that matches the required response schema exactly. "
                        "Return JSON only and do not add commentary."
                    ),
                },
            ]
            repaired = self._post(
                messages=repair_messages,
                response_format=response_format,
                trace_id=request.trace_id,
                attempt_offset=first.attempt_count,
                request_ids=first.request_ids,
                repair_attempted=True,
            )
            try:
                repaired_content = self._extract_content(repaired.response)
                output = request.response_model.model_validate_json(repaired_content)
            except (TypeError, ValueError, ValidationError) as exc:
                raise ModelStructureError(
                    "Model response failed structured validation after one repair",
                    trace=self._trace(
                        request.trace_id,
                        repaired.attempt_count,
                        repaired.request_ids,
                        repair_attempted=True,
                        error_type="structure",
                    ),
                ) from exc
            return ModelResponse(
                output=output,
                usage=self._extract_usage(repaired.response),
                trace=self._trace(
                    request.trace_id,
                    repaired.attempt_count,
                    repaired.request_ids,
                    repair_attempted=True,
                ),
            )
        return ModelResponse(
            output=output,
            usage=self._extract_usage(first.response),
            trace=self._trace(request.trace_id, first.attempt_count, first.request_ids),
        )

    def _post(
        self,
        *,
        messages: list[dict[str, str]],
        response_format: dict[str, Any],
        trace_id: str,
        attempt_offset: int,
        request_ids: tuple[str, ...],
        repair_attempted: bool,
    ) -> _TransportResult:
        collected_request_ids = list(request_ids)
        total_attempts = attempt_offset
        for retry_index in range(self.config.max_transport_retries + 1):
            total_attempts += 1
            try:
                response = self.client.post(
                    f"{self.config.api_base.rstrip('/')}/chat/completions",
                    headers={
                        "Authorization": f"Bearer {self.config.api_key}",
                        "Content-Type": "application/json",
                    },
                    json={
                        "model": self.config.model,
                        "temperature": 0,
                        "response_format": response_format,
                        "messages": messages,
                    },
                    timeout=self.config.timeout_seconds,
                )
            except (httpx.TimeoutException, httpx.TransportError) as exc:
                if retry_index < self.config.max_transport_retries:
                    self.sleep(0.05 * (2**retry_index))
                    continue
                raise ModelTransportError(
                    f"Model transport failed after {total_attempts} attempts",
                    trace=self._trace(
                        trace_id,
                        total_attempts,
                        tuple(collected_request_ids),
                        repair_attempted=repair_attempted,
                        error_type="transport",
                    ),
                ) from exc
            request_id = self._request_id(response)
            if request_id:
                collected_request_ids.append(request_id)
            status_code = int(response.status_code)
            if status_code == 429 or status_code >= 500:
                if retry_index < self.config.max_transport_retries:
                    self.sleep(0.05 * (2**retry_index))
                    continue
                raise ModelTransportError(
                    f"Model provider returned retryable status {status_code} after {total_attempts} attempts",
                    trace=self._trace(
                        trace_id,
                        total_attempts,
                        tuple(collected_request_ids),
                        repair_attempted=repair_attempted,
                        error_type="transport",
                    ),
                )
            if status_code >= 400:
                raise ModelTransportError(
                    f"Model provider rejected the request with status {status_code}",
                    trace=self._trace(
                        trace_id,
                        total_attempts,
                        tuple(collected_request_ids),
                        repair_attempted=repair_attempted,
                        error_type="transport",
                    ),
                )
            return _TransportResult(
                response=response,
                attempt_count=total_attempts,
                request_ids=tuple(collected_request_ids),
            )
        raise AssertionError("unreachable")

    def _response_format(self, response_model: type[BaseModel]) -> dict[str, Any]:
        if self.profile.structured_output_mode == "json_schema":
            return {
                "type": "json_schema",
                "json_schema": {
                    "name": response_model.__name__,
                    "strict": True,
                    "schema": response_model.model_json_schema(),
                },
            }
        return {"type": "json_object"}

    @staticmethod
    def _extract_content(response: Any) -> str:
        try:
            payload = response.json()
            content = payload["choices"][0]["message"]["content"]
        except (AttributeError, IndexError, KeyError, TypeError, ValueError) as exc:
            raise ValueError("Model response envelope is invalid") from exc
        if not isinstance(content, str):
            raise ValueError("Model response content is not text")
        return content.strip()

    @staticmethod
    def _extract_usage(response: Any) -> dict[str, int]:
        try:
            raw_usage = response.json().get("usage", {})
        except (AttributeError, TypeError, ValueError):
            return {}
        if not isinstance(raw_usage, dict):
            return {}
        return {
            key: value
            for key, value in raw_usage.items()
            if isinstance(key, str) and isinstance(value, int) and not isinstance(value, bool)
        }

    @staticmethod
    def _request_id(response: Any) -> str:
        headers = getattr(response, "headers", {})
        return str(headers.get("x-request-id") or headers.get("request-id") or "")

    def _trace(
        self,
        trace_id: str,
        attempt_count: int,
        request_ids: tuple[str, ...],
        *,
        repair_attempted: bool = False,
        error_type: str = "",
    ) -> ModelTrace:
        return ModelTrace(
            trace_id=trace_id,
            provider=self.config.provider,
            model=self.config.model,
            attempt_count=attempt_count,
            request_ids=request_ids,
            repair_attempted=repair_attempted,
            error_type=error_type,
        )
