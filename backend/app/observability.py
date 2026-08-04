from __future__ import annotations

import json
import logging
from time import perf_counter
from typing import Any

from prometheus_client import Counter, Histogram


HTTP_REQUESTS = Counter(
    "experimentops_http_requests_total",
    "HTTP requests handled by ExperimentOps",
    ("method", "route", "status"),
)
HTTP_DURATION = Histogram(
    "experimentops_http_request_duration_seconds",
    "ExperimentOps HTTP request latency",
    ("method", "route"),
)
INVESTIGATIONS = Counter(
    "experimentops_investigations_started_total",
    "Investigation requests by requested and used policy",
    ("policy_requested", "policy_used"),
)
POLICY_DEGRADATIONS = Counter(
    "experimentops_policy_degradations_total",
    "Policy fallbacks to deterministic behavior",
    ("policy_requested", "reason_class"),
)
APPROVAL_DECISIONS = Counter(
    "experimentops_approval_decisions_total",
    "Approval decisions",
    ("decision",),
)


logger = logging.getLogger("experimentops.request")


def observe_http(method: str, route: str, status_code: int, started_at: float) -> None:
    HTTP_REQUESTS.labels(method=method, route=route, status=str(status_code)).inc()
    HTTP_DURATION.labels(method=method, route=route).observe(perf_counter() - started_at)


def log_request(
    *,
    trace_id: str,
    method: str,
    route: str,
    status_code: int,
    duration_ms: float,
) -> None:
    payload: dict[str, Any] = {
        "event": "http_request",
        "trace_id": trace_id,
        "method": method,
        "route": route,
        "status_code": status_code,
        "duration_ms": round(duration_ms, 3),
    }
    logger.info(json.dumps(payload, ensure_ascii=False, separators=(",", ":")))
