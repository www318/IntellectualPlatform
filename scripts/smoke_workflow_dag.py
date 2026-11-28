"""Run a disposable DAG through the API, Temporal and node activities."""
import json
import time
import uuid

import httpx


def main() -> None:
    suffix = uuid.uuid4().hex[:8]
    with httpx.Client(base_url="http://api:8000", timeout=15) as client:
        registration = client.post("/api/auth/register", json={"tenant_name": f"DAG smoke {suffix}", "name": "Admin", "email": f"dag-{suffix}@example.test", "password": "smoke-workflow-password-123"})
        registration.raise_for_status()
        headers = {"Authorization": f"Bearer {registration.json()['access_token']}"}
        definition = {"name": f"parallel-sum-{suffix}", "description": "Compose integration smoke", "definition": {"nodes": [{"id": "draft", "type": "DATA_SET", "data": {"value": 1}}]}}
        created = client.post("/v1/workflows", headers=headers, json=definition)
        created.raise_for_status()
        workflow_id = created.json()["id"]
        dag = {"nodes": [
            {"id": "crm", "type": "DATA_SET", "data": {"value": 10}, "compensate": {"action": "mark_compensated"}},
            {"id": "erp", "type": "DATA_SET", "data": {"value": 7}},
            {"id": "sum", "type": "DATA_SUM", "depends_on": ["crm", "erp"]},
            {"id": "approved", "type": "DATA_SET", "depends_on": ["sum"], "condition": {"source": "sum", "operator": "equals", "value": 17}, "data": {"value": "yes"}},
        ]}
        published = client.post(f"/v1/workflows/{workflow_id}/versions", headers=headers, json=dag)
        published.raise_for_status()
        started = client.post(f"/v1/workflows/{workflow_id}/runs", headers=headers, json={})
        started.raise_for_status()
        run_id = started.json()["run_id"]
        for _ in range(80):
            state = client.get(f"/v1/workflows/runs/{run_id}", headers=headers)
            state.raise_for_status()
            payload = state.json()
            if payload["status"] in {"SUCCEEDED", "FAILED"}:
                break
            time.sleep(0.25)
        else:
            raise AssertionError("Temporal DAG did not finish in 20 seconds")
        assert payload["status"] == "SUCCEEDED", payload
        result = payload["result"]
        assert result["results"]["sum"] == 17 and result["results"]["approved"] == "yes", result
        assert len(payload["nodes"]) == 4, payload["nodes"]
        print(json.dumps({"workflow_id": workflow_id, "run_id": run_id, "status": payload["status"], "result": result}))


if __name__ == "__main__":
    main()
