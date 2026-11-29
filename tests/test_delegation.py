"""Autonomy v3: sandboxed child runs and explicit Agent-to-Agent delegation."""
from __future__ import annotations

import asyncio
import json
import uuid

from services.api import database
from services.agent_runtime.execution import make_executor
from services.agent_runtime.orchestrator import PlanStep, TransientToolError
from services.agent_runtime.tool_policy import apply_sandbox, filter_tools, normalize_policy


def _headers(account: dict) -> dict:
    return {"Authorization": f"Bearer {account['access_token']}"}


def _kb_with_document(db, tenant_id: str, user_id: str) -> str:
    kb_id, doc_id = str(uuid.uuid4()), str(uuid.uuid4())
    content = "Deploys use a signed release and are verified against the health endpoint."
    db.execute(
        "INSERT INTO knowledge_bases(id,tenant_id,name,created_by) VALUES(?,?,'Delegation KB',?)",
        (kb_id, tenant_id, user_id),
    )
    db.execute(
        "INSERT INTO documents(id,tenant_id,knowledge_base_id,filename,media_type,content,byte_size,status,created_by) "
        "VALUES(?,?,?,'runbook.txt','text/plain',?,?,'indexed',?)",
        (doc_id, tenant_id, kb_id, content, len(content), user_id),
    )
    db.commit()
    return kb_id


def _insert_run(db, tenant_id: str, user_id: str, agent_id: str, kb_id: str,
                depth: int, profile: str = "standard") -> tuple[str, str]:
    conversation_id, run_id = str(uuid.uuid4()), str(uuid.uuid4())
    db.execute(
        "INSERT INTO agent_conversations(id,tenant_id,user_id,knowledge_base_id,title) "
        "VALUES(?,?,?,?,'parent')",
        (conversation_id, tenant_id, user_id, kb_id),
    )
    db.execute(
        "INSERT INTO agent_runs(id,tenant_id,user_id,agent_id,knowledge_base_id,conversation_id,"
        "question,status,allowed_tools,max_risk_level,delegation_depth,sandbox_profile) "
        "VALUES(?,?,?,?,?,?,'parent run','running',?,'CRITICAL',?,?)",
        (run_id, tenant_id, user_id, agent_id, kb_id, conversation_id, [], depth, profile),
    )
    db.commit()
    return run_id, conversation_id


def test_delegation_runs_a_restricted_child_and_records_the_audit():
    from fastapi.testclient import TestClient

    from conftest import register_account
    from services.api.main import app

    account = register_account("Delegation Tenant")
    tenant_id, user_id = account["user"]["tenant_id"], account["user"]["id"]
    db = database.connect(tenant_id)
    try:
        kb_id = _kb_with_document(db, tenant_id, user_id)
    finally:
        db.close()

    with TestClient(app) as client:
        parent = client.get("/api/agents", headers=_headers(account)).json()[0]
        created = client.post(
            "/api/agents",
            headers=_headers(account),
            json={"name": "Release Specialist", "description": "Owns release questions", "max_steps": 3},
        )
        assert created.status_code == 201, created.text
        target = created.json()

        delegated = client.post(
            f"/api/agents/{parent['id']}/delegate",
            headers=_headers(account),
            json={
                "target_agent_id": target["id"],
                "knowledge_base_id": kb_id,
                "question": "How is a release deployed and verified?",
            },
        )
        assert delegated.status_code == 201, delegated.text
        body = delegated.json()
        assert body["status"] == "completed", body
        assert body["child_status"] == "completed"
        assert body["parent_run_id"] != body["child_run_id"]
        assert body["answer"]

        ledger = client.get("/api/agent/delegations", headers=_headers(account))
        assert ledger.status_code == 200
        records = ledger.json()
        assert [record["id"] for record in records] == [body["delegation_id"]]
        assert records[0]["status"] == "completed"
        assert records[0]["parent_agent_name"] == parent["name"]
        assert records[0]["target_agent_name"] == "Release Specialist"
        assert records[0]["child_run_status"] == "completed"
        assert records[0]["child_sandbox_profile"] == "restricted"
        assert records[0]["child_delegation_depth"] == 1

    db = database.connect(tenant_id)
    try:
        child = db.execute(
            "SELECT parent_run_id,delegation_depth,sandbox_profile,max_risk_level,allowed_tools,status "
            "FROM agent_runs WHERE id=?",
            (body["child_run_id"],),
        ).fetchone()
        assert str(child["parent_run_id"]) == body["parent_run_id"]
        assert child["delegation_depth"] == 1
        assert child["sandbox_profile"] == "restricted"
        assert child["max_risk_level"] == "MEDIUM"
        allowed = child["allowed_tools"]
        assert (json.loads(allowed) if isinstance(allowed, str) else allowed) == []
        assert child["status"] == "completed"
        steps = db.execute(
            "SELECT tool_name FROM agent_run_steps WHERE run_id=? AND status='completed'",
            (body["child_run_id"],),
        ).fetchall()
        assert [step["tool_name"] for step in steps] == ["knowledge_search"]
        audit = db.execute(
            "SELECT action FROM audit_logs WHERE tenant_id=? AND resource_id=? ORDER BY created_at",
            (tenant_id, body["delegation_id"]),
        ).fetchall()
        assert [row["action"] for row in audit] == ["agent.delegate.start", "agent.delegate"]
    finally:
        db.close()


def test_delegation_rejects_self_cross_tenant_and_depth_overflow():
    from fastapi.testclient import TestClient

    from conftest import register_account
    from services.api.main import app

    account = register_account("Delegation Guard Tenant")
    other = register_account("Delegation Other Tenant")
    tenant_id, user_id = account["user"]["tenant_id"], account["user"]["id"]
    db = database.connect(tenant_id)
    try:
        kb_id = _kb_with_document(db, tenant_id, user_id)
        parent_agent_id = db.execute(
            "SELECT id FROM agent_definitions WHERE tenant_id=? AND name='Knowledge Assistant'", (tenant_id,)
        ).fetchone()["id"]
        deep_run_id, _ = _insert_run(db, tenant_id, user_id, str(parent_agent_id), kb_id, depth=1)
    finally:
        db.close()
    other_db = database.connect(other["user"]["tenant_id"])
    try:
        other_agent_id = other_db.execute(
            "SELECT id FROM agent_definitions WHERE tenant_id=? LIMIT 1", (other["user"]["tenant_id"],)
        ).fetchone()["id"]
    finally:
        other_db.close()

    with TestClient(app) as client:
        own_target = client.post(
            "/api/agents",
            headers=_headers(account),
            json={"name": "Second Agent", "description": "", "max_steps": 3},
        ).json()
        same = client.post(
            f"/api/agents/{parent_agent_id}/delegate",
            headers=_headers(account),
            json={"target_agent_id": str(parent_agent_id), "knowledge_base_id": kb_id, "question": "hello"},
        )
        assert same.status_code == 422

        cross = client.post(
            f"/api/agents/{parent_agent_id}/delegate",
            headers=_headers(account),
            json={"target_agent_id": str(other_agent_id), "knowledge_base_id": kb_id, "question": "hello"},
        )
        assert cross.status_code == 422

        overflow = client.post(
            f"/api/agents/{parent_agent_id}/delegate",
            headers=_headers(account),
            json={
                "target_agent_id": own_target["id"], "knowledge_base_id": kb_id,
                "question": "hello", "parent_run_id": deep_run_id,
            },
        )
        assert overflow.status_code == 422

        db = database.connect(tenant_id)
        try:
            db.execute("UPDATE agent_definitions SET status='inactive' WHERE id=?", (own_target["id"],))
            db.commit()
        finally:
            db.close()
        inactive = client.post(
            f"/api/agents/{parent_agent_id}/delegate",
            headers=_headers(account),
            json={"target_agent_id": own_target["id"], "knowledge_base_id": kb_id, "question": "hello"},
        )
        assert inactive.status_code == 422


def test_restricted_policy_excludes_approval_tools_and_caps_risk():
    tools = [
        {"name": "knowledge_search", "risk_level": "LOW", "requires_approval": False},
        {"name": "calendar_write", "risk_level": "LOW", "requires_approval": True},
        {"name": "crm_delete", "risk_level": "HIGH", "requires_approval": False},
    ]
    assert [tool["name"] for tool in filter_tools(tools, [], "MEDIUM", True)] == ["knowledge_search"]

    policy = normalize_policy(["crm_delete"], "CRITICAL")
    clamped = apply_sandbox(policy, "restricted")
    assert clamped["max_risk_level"] == "MEDIUM"
    assert clamped["exclude_approval_required"] is True
    assert apply_sandbox(policy, "standard")["max_risk_level"] == "CRITICAL"


def test_executor_enforces_call_budget_and_result_size(monkeypatch):
    from conftest import register_account

    account = register_account("Sandbox Budget Tenant")
    tenant_id, user_id = account["user"]["tenant_id"], account["user"]["id"]
    db = database.connect(tenant_id)
    try:
        agent_id = db.execute(
            "SELECT id FROM agent_definitions WHERE tenant_id=? AND name='Knowledge Assistant'", (tenant_id,)
        ).fetchone()["id"]
        tool_id = str(uuid.uuid4())
        db.execute(
            "INSERT INTO tool_definitions(id,tenant_id,name,version,description,input_schema_json,transport,risk_level) "
            "VALUES(?,?,'sandbox_echo','1.0.0','echo',?,'builtin','LOW')",
            (tool_id, tenant_id, json.dumps({"type": "object", "properties": {}})),
        )
        db.execute(
            "INSERT INTO agent_tool_bindings(id,tenant_id,agent_id,tool_id,enabled) VALUES(?,?,?,?,TRUE)",
            (str(uuid.uuid4()), tenant_id, agent_id, tool_id),
        )
        db.commit()

        identity = {"tenant_id": tenant_id, "user_id": user_id, "agent_id": str(agent_id)}
        step = PlanStep(step_id="s1", tool="sandbox_echo", arguments={})

        monkeypatch.setenv("IPX_RUN_MAX_TOOL_CALLS", "1")
        executor = make_executor(db, tenant_id, identity, "", None, lambda name, arguments: {"ok": True})
        assert asyncio.run(executor(step, {})) == {"ok": True}
        try:
            asyncio.run(executor(step, {}))
        except TransientToolError as error:
            assert error.reason == "budget_exceeded"
        else:  # pragma: no cover - the budget must reject the second call
            raise AssertionError("the tool call budget was not enforced")

        monkeypatch.setenv("IPX_RUN_MAX_TOOL_CALLS", "10")
        monkeypatch.setenv("IPX_TOOL_MAX_RESULT_BYTES", "1024")
        large = make_executor(
            db, tenant_id, identity, "", None, lambda name, arguments: {"text": "x" * 4096},
        )
        try:
            asyncio.run(large(step, {}))
        except TransientToolError as error:
            assert error.reason == "result_too_large"
        else:  # pragma: no cover - the result budget must reject the payload
            raise AssertionError("the result size budget was not enforced")
    finally:
        db.close()
