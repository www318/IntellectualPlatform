"""Connector Hub 变更事件消费者：解析与位点提交语义。"""
from __future__ import annotations

import importlib.util
import json
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location("connector_event_consumer", ROOT / "scripts/connector_event_consumer.py")
consumer_script = importlib.util.module_from_spec(SPEC)
assert SPEC.loader is not None
SPEC.loader.exec_module(consumer_script)


def _event(**overrides) -> dict:
    data = {
        "data_source_id": "source-1", "external_id": "docs/a.md",
        "change_type": "added", "document_id": "doc-1", "checksum": "abc",
    }
    data.update(overrides.pop("data", {}))
    return {
        "id": "event-1", "type": consumer_script.TOPIC,
        "occurred_at": "2026-11-29T10:00:00+00:00", "tenant_id": "tenant-1",
        "trace_id": "trace-1", "data": data, **overrides,
    }


def test_parse_event_accepts_the_contract_shape():
    event = consumer_script.parse_event(json.dumps(_event()).encode())
    assert event["data"]["change_type"] == "added"


def test_parse_event_rejects_wrong_type_or_missing_fields():
    with pytest.raises(ValueError, match="unsupported"):
        consumer_script.parse_event(json.dumps({**_event(), "type": "other"}).encode())
    broken = _event()
    broken["data"] = {"data_source_id": "s"}
    with pytest.raises(ValueError, match="required"):
        consumer_script.parse_event(json.dumps(broken).encode())
    with pytest.raises(ValueError, match="JSON"):
        consumer_script.parse_event(b"not-json")


def test_consume_commits_after_each_event_and_respects_limit():
    class Message:
        def __init__(self, body):
            self.value = body

    class FakeConsumer:
        def __init__(self):
            self.pending = [[Message(json.dumps(_event()).encode()), Message(b"bad-json")]]
            self.commits = 0

        def poll(self, timeout_ms):
            return self.pending.pop(0) if self.pending else []

        def commit(self):
            self.commits += 1

        def close(self):
            pass

    fake = FakeConsumer()
    processed = consumer_script.consume("broker:9092", "group", limit=0, consumer=fake)
    assert processed == 1
    # 一条有效 + 一条无效事件都提交了位点。
    assert fake.commits == 2
