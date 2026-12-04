"""BW-09-02：网关预算推送的单元测试。

只验证契约与幂等语义，不依赖真实数据库或设备网关。
"""
from __future__ import annotations

import sys
import types

import pytest

from services.agent_runtime import browser_budget


class FakeCursor:
    def __init__(self, row):
        self._row = row

    def fetchone(self):
        return self._row


class FakeDb:
    """按 SQL 里出现的表名返回预设用量。"""

    def __init__(self, tokens=0, cost_usd=0.0):
        self.tokens = tokens
        self.cost_usd = cost_usd
        self.queries = []

    def execute(self, sql, params=()):
        self.queries.append((sql, params))
        if "model_usage" in sql:
            return FakeCursor({"spent": self.tokens})
        if "cost_entries" in sql:
            return FakeCursor({"spent": self.cost_usd})
        raise AssertionError(f"unexpected query: {sql}")


@pytest.fixture()
def captured(monkeypatch):
    """替换 device_tools.call_device_tool，记录推送并可模拟失败。"""
    calls = []
    fail = {"error": None}
    module = types.ModuleType("services.agent_runtime.device_tools")

    class DeviceError(RuntimeError):
        pass

    def call_device_tool(tenant_id, tool_name, arguments, timeout_ms=30_000,
                         run_id=None, device_id=None, route=None):
        calls.append({
            "tenant_id": tenant_id, "tool": tool_name, "arguments": arguments,
            "run_id": run_id, "device_id": device_id,
        })
        if fail["error"]:
            raise DeviceError(fail["error"])
        return {"status": "applied"}

    module.DeviceError = DeviceError
    module.call_device_tool = call_device_tool
    monkeypatch.setitem(sys.modules, "services.agent_runtime.device_tools", module)
    return calls, fail


def test_run_usage_derives_tokens_and_microusd():
    db = FakeDb(tokens=12_500, cost_usd=0.032)
    usage = browser_budget.run_usage(db, "t1", "run_1")
    assert usage == {"tokens": 12_500, "cost_microusd": 32_000}
    # 只统计该 run，且成本只取 USD。
    assert all(params[0] == "t1" for _, params in db.queries)
    assert any("currency='USD'" in sql for sql, _ in db.queries)


def test_run_usage_without_run_id_is_zero():
    db = FakeDb(tokens=999, cost_usd=9.99)
    assert browser_budget.run_usage(db, "t1", None) == {"tokens": 0, "cost_microusd": 0}
    assert db.queries == []


def test_sequence_is_strictly_increasing():
    values = [browser_budget.next_sequence() for _ in range(50)]
    assert values == sorted(values)
    assert len(set(values)) == len(values)


def test_publish_sends_event_without_limits(captured):
    calls, _ = captured
    db = FakeDb(tokens=1_000, cost_usd=0.002)
    event = browser_budget.publish(db, "t1", "bt_1", "run_1", steps=4, device_id="dev-1")
    assert event["delivered"] is True
    assert event["type"] == browser_budget.EVENT_TYPE
    assert event["tokens"] == 1_000
    assert event["cost_microusd"] == 2_000
    assert event["steps"] == 4
    # 事件不携带 limits：桌面端无法借同步通道修改预算上限。
    assert "limits" not in event
    assert len(calls) == 1
    assert calls[0]["tool"] == "browser_task_budget_sync"
    assert calls[0]["device_id"] == "dev-1"


def test_publish_is_best_effort_when_device_is_offline(captured):
    calls, fail = captured
    fail["error"] = "device offline"
    db = FakeDb(tokens=5, cost_usd=0.0)
    event = browser_budget.publish(db, "t1", "bt_1", "run_1")
    assert event["delivered"] is False
    assert len(calls) == 1


def test_publish_from_tool_result_extracts_task(captured):
    calls, _ = captured
    db = FakeDb(tokens=7, cost_usd=0.0)
    result = {"status": "created", "task": {"id": "bt_9", "rootRunId": "run_9",
                                            "completedSteps": 2}}
    event = browser_budget.publish_from_tool_result(db, "t1", "browser_task_create", result)
    assert event is not None
    assert event["task_id"] == "bt_9"
    assert event["root_run_id"] == "run_9"
    assert event["steps"] == 2
    assert len(calls) == 1


def test_publish_from_tool_result_ignores_unrelated_tools(captured):
    calls, _ = captured
    db = FakeDb()
    assert browser_budget.publish_from_tool_result(db, "t1", "browser_click", {}) is None
    assert browser_budget.publish_from_tool_result(db, "t1", "browser_task_list",
                                                   {"tasks": []}) is None
    assert calls == []
