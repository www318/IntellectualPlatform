from __future__ import annotations

import asyncio
import json
from datetime import UTC, datetime, timedelta


def test_temporal_activity_executes_only_approved_snapshot(tmp_path, monkeypatch):
    import uuid

    from services.api import database
    from services.agent_runtime.approval_gate import snapshot_digest
    from services.approval_workflow.activities import finish_approval

    database.initialize()
    tenant_id, requester, approver = (str(uuid.uuid4()) for _ in range(3))
    kb_id, doc_id, execution_id, approval_id = (str(uuid.uuid4()) for _ in range(4))
    db = database.connect()
    try:
        db.execute("INSERT INTO tenants(id,name,slug) VALUES(?,?,?)", (tenant_id, "Tenant", tenant_id))
        database.set_tenant_context(db, tenant_id)
        for user in (requester, approver):
            db.execute("INSERT INTO users(id,tenant_id,email,display_name,password_hash) VALUES(?,?,?,?, 'hash')", (user, tenant_id, f"{user}@example.test", user))
        db.execute("INSERT INTO knowledge_bases(id,tenant_id,name,created_by) VALUES(?,?,?,?)", (kb_id, tenant_id, "Knowledge", requester))
        db.execute(
            "INSERT INTO documents(id,tenant_id,knowledge_base_id,filename,media_type,content,byte_size,status,created_by) "
            "VALUES(?,?,?,'policy.txt','text/plain','Annual leave is twenty days.',28,'indexed',?)",
            (doc_id, tenant_id, kb_id, requester),
        )
        agent_id = database.seed_agent_platform(db, tenant_id, requester)
        tool_id = db.execute("SELECT id FROM tool_definitions WHERE tenant_id=? AND name='knowledge_search'", (tenant_id,)).fetchone()["id"]
        arguments = {"knowledge_base_id": kb_id, "query": "annual leave days"}
        digest = snapshot_digest(tenant_id, requester, agent_id, tool_id, "knowledge_search", arguments)
        db.execute(
            "INSERT INTO tool_executions(id,tenant_id,agent_id,tool_id,requested_by,tool_name,status,arguments_json) "
            "VALUES(?,?,?,?,?,'knowledge_search','waiting_approval',?)",
            (execution_id, tenant_id, agent_id, tool_id, requester, json.dumps(arguments)),
        )
        db.execute(
            "INSERT INTO tool_approvals(id,tenant_id,execution_id,requested_by,approver_user_id,expires_at,arguments_sha256) "
            "VALUES(?,?,?,?,?,?,?)",
            (approval_id, tenant_id, execution_id, requester, approver, (datetime.now(UTC)+timedelta(hours=1)).isoformat(), digest),
        )
        db.commit()
    finally:
        db.close()
    request = {"approval_id": approval_id, "tenant_id": tenant_id, "execution_id": execution_id, "arguments_sha256": digest}
    try:
        asyncio.run(finish_approval(request, "APPROVED", requester))
    except RuntimeError as error:
        assert "assigned approver" in str(error)
    else:
        raise AssertionError("Requester must not approve their own operation")
    assert asyncio.run(finish_approval(request, "APPROVED", approver)) == "COMPLETED"
    db = database.connect()
    try:
        row = db.execute("SELECT status,result_json FROM tool_executions WHERE id=?", (execution_id,)).fetchone()
        assert row["status"] == "completed"
        assert "twenty days" in row["result_json"]
    finally:
        db.close()
