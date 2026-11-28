from __future__ import annotations

import asyncio
import uuid

from services.agent_runtime.durable import durable_executor, load_checkpoint, save_checkpoint
from services.agent_runtime.orchestrator import PlanStep, TransientToolError
from services.api import database


def _run_db(tmp_path, monkeypatch):
    database.initialize()
    tenant, user, kb, conversation, run = (str(uuid.uuid4()) for _ in range(5))
    db = database.connect()
    db.execute("INSERT INTO tenants(id,name,slug) VALUES(?,?,?)", (tenant, "Tenant", tenant))
    db.execute("INSERT INTO users(id,tenant_id,email,display_name,password_hash) VALUES(?,?,'u@example.test','User','hash')", (user, tenant))
    db.execute("INSERT INTO knowledge_bases(id,tenant_id,name,created_by) VALUES(?,?,'Knowledge',?)", (kb, tenant, user))
    db.execute("INSERT INTO agent_conversations(id,tenant_id,user_id,knowledge_base_id,title) VALUES(?,?,?,?,'Test')", (conversation, tenant, user, kb))
    db.execute("INSERT INTO agent_runs(id,tenant_id,user_id,knowledge_base_id,conversation_id,question,status) VALUES(?,?,?,?,?,'Question','running')", (run, tenant, user, kb, conversation))
    db.commit()
    return db, tenant, run


def test_completed_call_is_reused_and_checkpoint_is_immutable(tmp_path, monkeypatch):
    db, tenant, run = _run_db(tmp_path, monkeypatch)
    calls = []

    async def remote(step, arguments):
        calls.append(arguments)
        return {"answer": "saved"}

    step = PlanStep("step1", "crm", {"customer": "A"})
    executor = durable_executor(db, tenant, run, remote)
    assert asyncio.run(executor(step, {"customer": "A"})) == {"answer": "saved"}
    assert asyncio.run(executor(step, {"customer": "A"})) == {"answer": "saved"}
    assert len(calls) == 1
    save_checkpoint(db, tenant, run, "planner:0", "PLANNER", {"choice": "crm"})
    assert load_checkpoint(db, tenant, run, "planner:0") == {"choice": "crm"}
    try:
        save_checkpoint(db, tenant, run, "planner:0", "PLANNER", {"choice": "erp"})
    except RuntimeError:
        pass
    else:
        raise AssertionError("A saved planner decision must not change")
    db.close()


def test_interrupted_call_never_replays_automatically(tmp_path, monkeypatch):
    db, tenant, run = _run_db(tmp_path, monkeypatch)
    calls = []

    async def failed(step, arguments):
        calls.append(arguments)
        raise TimeoutError("remote result unknown")

    executor = durable_executor(db, tenant, run, failed)
    step = PlanStep("step1", "payment")
    for _ in range(2):
        try:
            asyncio.run(executor(step, {"amount": 10}))
        except TransientToolError as error:
            assert error.reason == "uncertain"
        else:
            raise AssertionError("Uncertain operations must stop")
    assert len(calls) == 1
    assert db.execute("SELECT status FROM agent_tool_executions WHERE run_id=?", (run,)).fetchone()[0] == "UNCERTAIN"
    db.close()


def test_feishu_reply_is_not_sent_twice_after_success(tmp_path, monkeypatch):
    from services.feishu_connector import worker

    database.initialize()
    tenant = str(uuid.uuid4())
    db = database.connect()
    db.execute("INSERT INTO tenants(id,name,slug) VALUES(?,?,?)", (tenant, "Tenant", tenant))
    db.commit()
    db.close()
    monkeypatch.setattr(worker, "_tenant_access_token", lambda client: "test-token")
    calls = []

    class Response:
        def raise_for_status(self):
            return None

        def json(self):
            return {"code": 0}

    class Client:
        def post(self, url, **kwargs):
            calls.append(kwargs)
            return Response()

    worker._send_reply(Client(), "message-1", "event-1", "Hello", tenant)
    worker._send_reply(Client(), "message-1", "event-1", "Hello", tenant)
    assert len(calls) == 1
    db = database.connect()
    assert db.execute("SELECT status FROM feishu_message_deliveries WHERE event_id='event-1'").fetchone()[0] == "SENT"
    db.close()


def test_remote_mcp_receives_stable_idempotency_header():
    from services.agent_runtime.durable import idempotency_key
    from services.agent_runtime.remote_mcp import RemoteMcpClient

    key = idempotency_key("tenant", "run", "step1")
    assert key == idempotency_key("tenant", "run", "step1")
    assert key != idempotency_key("tenant", "run", "step2")
    client = RemoteMcpClient("http://localhost:8201/mcp", "secret", allowed_hosts=["localhost"])
    headers = client._headers(b"{}", {"tenant_id": "tenant", "user_id": "user", "agent_id": "agent", "idempotency_key": key})
    assert headers["Idempotency-Key"] == key
