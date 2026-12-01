"""A paused Agent run must leave a real approval behind.

The chat path used to raise ``approval_required`` and stop there, so nobody was
notified and the run could never be resolved. These tests pin the hand-off:
the barrier records an execution + approval row, the outcome carries its id, and
the Feishu result message is derived from the decided approval.
"""
from __future__ import annotations

import asyncio
import json
import uuid
from datetime import UTC, datetime

import pytest

from services.agent_runtime import execution
from services.agent_runtime.orchestrator import (
    Plan,
    PlanStep,
    TransientToolError,
    execute_plan,
)
from services.api import database
from services.api.routers.common import db_datetime
from services.feishu_connector.approval_cards import _result_text


@pytest.fixture()
def db(tmp_path, monkeypatch):
    database.initialize()
    connection = database.connect()
    tenant_id = str(uuid.uuid4())
    owner_id, peer_id = str(uuid.uuid4()), str(uuid.uuid4())
    connection.execute("INSERT INTO tenants(id,name,slug) VALUES(?,?,?)", (tenant_id, "t", tenant_id))
    for user_id, email in ((owner_id, "owner@example.test"), (peer_id, "peer@example.test")):
        connection.execute(
            "INSERT INTO users(id,tenant_id,email,display_name,password_hash) VALUES(?,?,?,?,'x')",
            (user_id, tenant_id, email, email),
        )
    role_id = str(uuid.uuid4())
    connection.execute("INSERT INTO roles(id,tenant_id,name) VALUES(?,?,'admin')", (role_id, tenant_id))
    for user_id in (owner_id, peer_id):
        connection.execute(
            "INSERT INTO user_roles(tenant_id,user_id,role_id) VALUES(?,?,?)", (tenant_id, user_id, role_id)
        )
    connection.commit()
    yield connection, tenant_id, owner_id, peer_id
    connection.close()


def _tool(connection, tenant_id: str) -> dict:
    tool_id, agent_id = str(uuid.uuid4()), str(uuid.uuid4())
    connection.execute(
        "INSERT INTO agent_definitions(id,tenant_id,name) VALUES(?,?,'Assistant')", (agent_id, tenant_id)
    )
    connection.execute(
        "INSERT INTO tool_definitions(id,tenant_id,name,version,description,input_schema_json,"
        "transport,risk_level,enabled) VALUES(?,?,'crm_delete','1.0.0','d',?,'builtin','HIGH',TRUE)",
        (tool_id, tenant_id, json.dumps({"type": "object", "properties": {}})),
    )
    connection.commit()
    return {"id": tool_id, "name": "crm_delete", "agent_id": agent_id, "transport": "builtin"}


def test_barrier_records_a_pending_approval(db):
    connection, tenant_id, owner_id, peer_id = db
    tool = _tool(connection, tenant_id)
    identity = {"tenant_id": tenant_id, "user_id": owner_id, "agent_id": tool["agent_id"]}
    approval_id = execution.open_tool_approval(
        connection, tenant_id, identity, tool, {"record": "42"}
    )
    assert approval_id

    approval = connection.execute("SELECT * FROM tool_approvals WHERE id=?", (approval_id,)).fetchone()
    assert approval["status"] == "pending"
    assert approval["requested_by"] == owner_id
    assert approval["approver_user_id"] == peer_id, "the peer administrator must be the approver"
    assert db_datetime(approval["expires_at"]) > datetime.now(UTC)
    assert len(approval["arguments_sha256"]) == 64

    execution_row = connection.execute(
        "SELECT * FROM tool_executions WHERE id=?", (approval["execution_id"],)
    ).fetchone()
    assert execution_row["status"] == "waiting_approval"
    assert json.loads(execution_row["arguments_json"]) == {"record": "42"}


def test_barrier_refuses_to_self_approve(db):
    """Without a second administrator the step stays blocked, not self-approved."""
    connection, tenant_id, owner_id, peer_id = db
    connection.execute("DELETE FROM user_roles WHERE user_id=?", (peer_id,))
    connection.commit()
    tool = _tool(connection, tenant_id)
    identity = {"tenant_id": tenant_id, "user_id": owner_id, "agent_id": tool["agent_id"]}

    assert execution.open_tool_approval(connection, tenant_id, identity, tool, {}) is None
    assert connection.execute("SELECT COUNT(*) FROM tool_approvals").fetchone()[0] == 0


def test_paused_step_carries_the_approval_id():
    async def scenario():
        async def executor(step, arguments):
            raise TransientToolError("needs approval", "approval_required", approval_id="approval-1")

        plan = Plan(steps=[PlanStep(step_id="s1", tool="crm_delete", arguments={})], question="q")
        return await execute_plan(plan, executor)

    outcomes = asyncio.run(scenario())
    assert outcomes[0].status == "waiting_approval"
    assert outcomes[0].approval_id == "approval-1"
    assert outcomes[0].to_dict()["approval_id"] == "approval-1"


def test_result_text_reports_the_decision():
    assert "审批已拒绝" in _result_text({"decision": "rejected"})
    assert "超时" in _result_text({"decision": "expired"})
    assert "600 元" in _result_text({"decision": "approved", "result_json": json.dumps({"answer": "上限 600 元"})})
    assert "执行完成" in _result_text({"decision": "approved", "result_json": None})
    assert "执行失败" in _result_text({"decision": "approved", "error": "boom"})


class _Cursor(list):
    def fetchall(self) -> list:
        return list(self)


class _FakeConnection:
    """足够回答审批结果投递循环的最小连接。"""

    def __init__(self, rows: list[dict]) -> None:
        self.rows = rows
        self.notified: list[tuple] = []
        self.tenant_contexts: list[str] = []

    def execute(self, sql: str, params=()):
        if "ipx_feishu_pending_approval_results" in sql:
            return _Cursor(self.rows)
        if sql.startswith("UPDATE feishu_approval_origins"):
            self.notified.append(params)
        return _Cursor()

    def set_tenant_context(self, tenant_id: str) -> None:
        self.tenant_contexts.append(tenant_id)

    def commit(self) -> None:
        return None

    def close(self) -> None:
        return None


def test_delivery_waits_until_the_approved_tool_has_a_result(monkeypatch):
    from services.feishu_connector import approval_cards

    connection = _FakeConnection([{
        "approval_id": "a1", "tenant_id": "t1", "message_id": "m1",
        "decision": "approved", "execution_status": "running",
        "result_json": {}, "error": None,
    }])
    sent: list[tuple] = []
    monkeypatch.setattr(approval_cards, "connect", lambda *a, **k: connection)
    monkeypatch.setattr(approval_cards, "_send_reply", lambda *args: sent.append(args))

    assert approval_cards.deliver_approval_results() == 0
    assert sent == [] and connection.notified == [], "审批已通过但结果未落库时不能抢跑"


def test_delivery_sends_the_tool_answer_once_it_exists(monkeypatch):
    from services.feishu_connector import approval_cards

    connection = _FakeConnection([{
        "approval_id": "a1", "tenant_id": "t1", "message_id": "m1",
        "decision": "approved", "execution_status": "completed",
        "result_json": {"answer": "每晚上限 600 元"}, "error": None,
    }])
    sent: list[tuple] = []
    monkeypatch.setattr(approval_cards, "connect", lambda *a, **k: connection)
    monkeypatch.setattr(approval_cards, "_send_reply", lambda *args: sent.append(args))

    assert approval_cards.deliver_approval_results() == 1
    assert "600" in sent[0][3]
    assert connection.notified == [("a1",)]
