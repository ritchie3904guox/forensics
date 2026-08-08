from __future__ import annotations

from collections.abc import Callable
from typing import Any


class RawLlmBaseline:
    """Thin adapter that deliberately exposes an ungoverned full catalog."""

    def __init__(self, invoke: Callable[[dict[str, Any]], dict[str, Any]]):
        self.invoke = invoke

    def decide(self, payload: dict[str, Any]) -> dict[str, Any]:
        return self.invoke(payload)
