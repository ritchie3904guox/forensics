from __future__ import annotations

from dataclasses import dataclass
from typing import Callable, Protocol

from redis import Redis

from app.experiment_store import ExperimentStore
from app.model_backend import ModelBackendConfig, ModelConfigurationError, ProviderRegistry


class RedisClient(Protocol):
    def ping(self) -> bool: ...

    def close(self) -> None: ...


RedisFactory = Callable[..., RedisClient]


class DependencyReadiness(Protocol):
    def status(self) -> str: ...


@dataclass(frozen=True)
class ReadinessReport:
    ready: bool
    checks: dict[str, str]


class ReadinessProbe:
    def __init__(
        self,
        store: ExperimentStore,
        *,
        redis_url: str,
        require_queue: bool,
        redis_factory: RedisFactory | None = None,
        require_model: bool = False,
        model_config: ModelBackendConfig | None = None,
        provider_registry: ProviderRegistry | None = None,
        require_runbook: bool = False,
        runbook_readiness: DependencyReadiness | None = None,
    ):
        self.store = store
        self.redis_url = redis_url
        self.require_queue = require_queue
        self.redis_factory = redis_factory or Redis.from_url
        self.require_model = require_model
        self.model_config = model_config
        self.provider_registry = provider_registry or ProviderRegistry.with_defaults()
        self.require_runbook = require_runbook
        self.runbook_readiness = runbook_readiness

    def check(self) -> ReadinessReport:
        checks = {"database": self._database_status()}
        checks["queue"] = self._queue_status() if self.require_queue else "not_required"
        checks["model"] = self._model_status() if self.require_model else "not_required"
        checks["runbook"] = self._runbook_status() if self.require_runbook else "not_required"
        return ReadinessReport(
            ready=all(status in {"ready", "not_required"} for status in checks.values()),
            checks=checks,
        )

    def _database_status(self) -> str:
        try:
            self.store.ping()
        except Exception:
            return "unavailable"
        return "ready"

    def _runbook_status(self) -> str:
        if self.runbook_readiness is None:
            return "unavailable"
        return self.runbook_readiness.status()

    def _model_status(self) -> str:
        if self.model_config is None:
            return "unavailable"
        try:
            self.provider_registry.resolve(self.model_config)
        except ModelConfigurationError:
            return "unavailable"
        return "ready"

    def _queue_status(self) -> str:
        if not self.redis_url:
            return "unavailable"
        client: RedisClient | None = None
        try:
            client = self.redis_factory(
                url=self.redis_url,
                socket_connect_timeout=1.0,
                socket_timeout=1.0,
                decode_responses=True,
            )
            if not client.ping():
                return "unavailable"
        except Exception:
            return "unavailable"
        finally:
            if client is not None:
                try:
                    client.close()
                except Exception:
                    pass
        return "ready"
