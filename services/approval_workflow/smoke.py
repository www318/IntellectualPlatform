"""Run a disposable local approval flow through API, Temporal and Activity."""
from __future__ import annotations

import json
import os
import time
import uuid

import httpx

from services.api import identity
from services.api.database import connect


def main() -> None:
    unique = uuid.uuid4().hex[:12]
    with httpx.Client(base_url="http://api:8000", timeout=10) as client:
        registered = client.post("/api/auth/register", json={"tenant_name": f"Approval Smoke {unique}", "name": "Requester", "email": f"requester-{unique}@example.test", "password": "local-smoke-password-123"})
        registered.raise_for_status()
        account = registered.json()
        tenant_id, requester_id = account["user"]["tenant_id"], account["user"]["id"]
        requester_headers = {"Authorization": f"Bearer {account['access_token']}", "Accept": "application/json, text/event-stream"}
        kb_response = client.post("/api/knowledge-bases", headers=requester_headers, json={"name": "Smoke Knowledge", "description": ""})
        kb_response.raise_for_status()
        kb_id = kb_response.json()["id"]

        approver_id = str(uuid.uuid4())
        db = connect(tenant_id)
        try:
            db.execute("INSERT INTO users(id,tenant_id,email,display_name,password_hash) VALUES(?,?,?,?,?)", (approver_id, tenant_id, f"approver-{unique}@example.test", "Approver", "smoke-only"))
            role_id = db.execute("SELECT id FROM roles WHERE tenant_id=? AND name='admin'", (tenant_id,)).fetchone()["id"]
            db.execute("INSERT INTO user_roles(tenant_id,user_id,role_id) VALUES(?,?,?)", (tenant_id, approver_id, role_id))
            db.execute("INSERT INTO documents(id,tenant_id,knowledge_base_id,filename,media_type,content,byte_size,status,created_by) VALUES(?,?,?,?,?,?,?,'indexed',?)", (str(uuid.uuid4()), tenant_id, kb_id, "policy.txt", "text/plain", "Annual leave is twenty days per year.", 37, requester_id))
            tool = db.execute("SELECT id FROM tool_definitions WHERE tenant_id=? AND name='knowledge_search'", (tenant_id,)).fetchone()
            db.execute("UPDATE tool_definitions SET risk_level='HIGH' WHERE id=?", (tool["id"],))
            agent_id = db.execute("SELECT id FROM agent_definitions WHERE tenant_id=? AND name='Knowledge Assistant'", (tenant_id,)).fetchone()["id"]
            db.commit()
        finally:
            db.close()

        call = client.post("/api/mcp", headers=requester_headers, json={"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"agent_id": agent_id, "name": "knowledge_search", "arguments": {"knowledge_base_id": kb_id, "query": "How many annual leave days?"}, "approver_user_id": approver_id}})
        call.raise_for_status()
        result = call.json()["result"]["structuredContent"]
        assert result["approval_required"], call.text
        approval_id = result["approval_id"]
        db = connect(tenant_id)
        try:
            execution_id = db.execute("SELECT execution_id FROM tool_approvals WHERE id=?", (approval_id,)).fetchone()["execution_id"]
            assert db.execute("SELECT status FROM tool_executions WHERE id=?", (execution_id,)).fetchone()["status"] == "waiting_approval"
        finally:
            db.close()
        pause = int(os.getenv("IPX_SMOKE_PAUSE_SECONDS", "0"))
        if pause:
            print(json.dumps({"approval_id": approval_id, "status": "waiting_approval", "pause_seconds": pause}), flush=True)
            time.sleep(pause)
        approver_token, _ = identity.service_token(tenant_id, approver_id)
        decision = client.post(f"/api/tool-approvals/{approval_id}/decision", headers={"Authorization": f"Bearer {approver_token}"}, json={"decision": "approved", "reason": "Local smoke test"})
        decision.raise_for_status()
        assert decision.json()["status"] == "decision_accepted"
        for _ in range(40):
            db = connect(tenant_id)
            try:
                row = db.execute("SELECT status,result_json,error FROM tool_executions WHERE id=?", (execution_id,)).fetchone()
                if row["status"] in {"completed", "failed"}:
                    break
            finally:
                db.close()
            time.sleep(0.25)
        else:
            raise AssertionError("Temporal approval activity did not finish within ten seconds")
        assert row["status"] == "completed", dict(row)
        assert "twenty days" in json.loads(row["result_json"])["answer"]
        print(json.dumps({"tenant_id": tenant_id, "approval_id": approval_id, "execution_id": execution_id, "status": row["status"]}))


if __name__ == "__main__":
    main()
