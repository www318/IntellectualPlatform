from __future__ import annotations

import asyncio
import json
from datetime import UTC, datetime, timedelta


def test_temporal_activity_executes_only_approved_snapshot(tmp_path, monkeypatch):
    from services.api import database
    from services.agent_runtime.approval_gate import snapshot_digest
    from services.approval_workflow.activities import finish_approval

    monkeypatch.setattr(database, "DB_PATH", str(tmp_path / "approval.db"))
    database.initialize()
    db = database.connect()
    db.execute("INSERT INTO tenants(id,name,slug) VALUES('tenant','Tenant','tenant')")
    for user in ("requester", "approver"):
        db.execute("INSERT INTO users(id,tenant_id,email,display_name,password_hash) VALUES(?,'tenant',?,?, 'hash')", (user, f"{user}@example.test", user))
    db.execute("INSERT INTO knowledge_bases(id,tenant_id,name) VALUES('kb','tenant','Knowledge')")
    db.execute("INSERT INTO documents(id,tenant_id,knowledge_base_id,filename,media_type,content,byte_size,status) VALUES('doc','tenant','kb','policy.txt','text/plain','Annual leave is twenty days.',28,'indexed')")
    agent_id = database.seed_agent_platform(db, "tenant", "requester")
    tool_id = db.execute("SELECT id FROM tool_definitions WHERE tenant_id='tenant' AND name='knowledge_search'").fetchone()["id"]
    arguments = {"knowledge_base_id": "kb", "query": "annual leave days"}
    digest = snapshot_digest("tenant", "requester", agent_id, tool_id, "knowledge_search", arguments)
    db.execute("INSERT INTO tool_executions(id,tenant_id,agent_id,tool_id,requested_by,tool_name,status,arguments_json) VALUES('execution','tenant',?,?,'requester','knowledge_search','waiting_approval',?)", (agent_id, tool_id, json.dumps(arguments)))
    db.execute("INSERT INTO tool_approvals(id,tenant_id,execution_id,requested_by,approver_user_id,expires_at,arguments_sha256) VALUES('approval','tenant','execution','requester','approver',?,?)", ((datetime.now(UTC)+timedelta(hours=1)).isoformat(), digest))
    db.commit()
    db.close()
    request = {"approval_id": "approval", "tenant_id": "tenant", "execution_id": "execution", "arguments_sha256": digest}
    try:
        asyncio.run(finish_approval(request, "APPROVED", "requester"))
    except RuntimeError as error:
        assert "assigned approver" in str(error)
    else:
        raise AssertionError("Requester must not approve their own operation")
    assert asyncio.run(finish_approval(request, "APPROVED", "approver")) == "COMPLETED"
    db = database.connect()
    row = db.execute("SELECT status,result_json FROM tool_executions WHERE id='execution'").fetchone()
    assert row["status"] == "completed"
    assert "twenty days" in row["result_json"]
    db.close()
