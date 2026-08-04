from __future__ import annotations

from types import SimpleNamespace

from app.event_stream import RedisInvestigationEventStream


class FakeRedis:
    def __init__(self):
        self.added = []

    def xadd(self, key, fields, id):
        self.added.append((key, fields, id))
        return id

    def xread(self, streams, count, block):
        key = next(iter(streams))
        return [
            (
                key.encode(),
                [
                    (
                        b"12-0",
                        {b"event_type": b"tool.completed", b"payload": b'{"action":"slice_metrics"}'},
                    )
                ],
            )
        ]


def test_redis_stream_uses_database_cursor_as_deterministic_stream_id() -> None:
    client = FakeRedis()
    stream = RedisInvestigationEventStream(client, prefix="test")
    record = SimpleNamespace(
        id=12,
        investigation_id="inv_123",
        event_type="tool.completed",
        payload={"action": "slice_metrics"},
    )

    stream.publish(record)
    events = stream.read("inv_123", after_id=11, block_ms=0)

    assert client.added[0][0] == "test:inv_123:events"
    assert client.added[0][2] == "12-0"
    assert events[0].id == 12
    assert events[0].event_type == "tool.completed"
    assert events[0].payload == {"action": "slice_metrics"}
