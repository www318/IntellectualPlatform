"""Disposable Compose smoke for queued Agent execution and result reuse."""
import json
import time
import uuid

import httpx

from services.api.database import connect


def main() -> None:
    suffix = uuid.uuid4().hex[:10]
    with httpx.Client(base_url="http://api:8000", timeout=15) as client:
        register = client.post("/api/auth/register", json={
            "tenant_name": f"Agent Smoke {suffix}", "name": "Tester",
            "email": f"tester-{suffix}@example.test", "password": "local-smoke-password-123",
        })
        register.raise_for_status()
        token = register.json()["access_token"]
        headers = {"Authorization": f"Bearer {token}"}
        kb = client.post("/api/knowledge-bases", headers=headers, json={"name": "Manuals", "description": ""})
        kb.raise_for_status()
        kb_id = kb.json()["id"]
        queued = client.post("/api/agent/runs", headers=headers,
                             json={"knowledge_base_id": kb_id, "question": "How many leave days?"})
        queued.raise_for_status()
        assert queued.json()["status"] == "queued", queued.text
        run_id = queued.json()["run_id"]
        for _ in range(80):
            run = client.get(f"/api/agent/runs/{run_id}", headers=headers)
            run.raise_for_status()
            if run.json()["status"] in {"completed", "failed", "waiting_approval"}:
                break
            time.sleep(0.25)
        else:
            raise AssertionError("Temporal Agent Worker did not finish within 20 seconds")
        assert run.json()["status"] == "completed", run.text
        db = connect(register.json()["user"]["tenant_id"])
        try:
            checkpoints = db.execute("SELECT COUNT(*) FROM agent_run_checkpoints WHERE run_id=?", (run_id,)).fetchone()[0]
            executions = db.execute("SELECT COUNT(*) FROM agent_tool_executions WHERE run_id=? AND status='SUCCEEDED'", (run_id,)).fetchone()[0]
        finally:
            db.close()
        assert checkpoints == 1 and executions == 1, (checkpoints, executions)
        resumed = client.post(f"/api/agent/runs/{run_id}/resume", headers=headers)
        resumed.raise_for_status()
        assert resumed.json()["reused"] is True
        print(json.dumps({"run_id": run_id, "status": run.json()["status"],
                          "checkpoints": checkpoints, "tool_executions": executions}))


if __name__ == "__main__":
    main()
