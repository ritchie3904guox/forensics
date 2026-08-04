from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Any, Protocol


@dataclass(frozen=True)
class StreamEvent:
    id: int
    event_type: str
    payload: dict[str, Any]


class EventRecord(Protocol):
    id: int
    investigation_id: str
    event_type: str
    payload: dict[str, Any]


class RedisInvestigationEventStream:
    """Redis Streams transport with deterministic IDs from the durable database log."""

    def __init__(self, client: Any, *, prefix: str = "experimentops"):
        self.client = client
        self.prefix = prefix

    def publish(self, event: EventRecord) -> None:
        key = self._key(event.investigation_id)
        fields = {
            "event_type": event.event_type,
            "payload": json.dumps(event.payload, ensure_ascii=False, separators=(",", ":")),
        }
        try:
            self.client.xadd(key, fields, id=f"{event.id}-0")
        except Exception as exc:
            # Retried outbox delivery can encounter an already-published deterministic ID.
            message = str(exc).lower()
            if "equal or smaller" not in message and "id specified" not in message:
                raise

    def read(
        self,
        investigation_id: str,
        *,
        after_id: int = 0,
        count: int = 100,
        block_ms: int = 0,
    ) -> list[StreamEvent]:
        rows = self.client.xread(
            {self._key(investigation_id): f"{after_id}-0"},
            count=count,
            block=block_ms,
        )
        events: list[StreamEvent] = []
        for _, entries in rows:
            for redis_id, fields in entries:
                raw_id = self._text(redis_id)
                event_type = self._text(fields.get(b"event_type", fields.get("event_type", "")))
                payload_text = self._text(fields.get(b"payload", fields.get("payload", "{}")))
                events.append(
                    StreamEvent(
                        id=int(raw_id.split("-", 1)[0]),
                        event_type=event_type,
                        payload=json.loads(payload_text),
                    )
                )
        return events

    def _key(self, investigation_id: str) -> str:
        return f"{self.prefix}:{investigation_id}:events"

    @staticmethod
    def _text(value: Any) -> str:
        return value.decode("utf-8") if isinstance(value, bytes) else str(value)
