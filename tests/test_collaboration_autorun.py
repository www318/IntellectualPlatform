"""协作运行：手动推进路径保持不变的回归。"""
from __future__ import annotations

from conftest import register_account


def _headers(account: dict) -> dict:
    return {"Authorization": f"Bearer {account['access_token']}"}


def _body() -> dict:
    return {
        "objective": "手动执行回归",
        "tasks": [
            {"id": "a", "title": "准备资料"},
            {"id": "b", "title": "撰写报告", "depends_on": ["a"]},
        ],
        "agents": [{"id": "agent-1", "name": "Agent One"}],
    }


def test_start_without_execute_keeps_manual_behaviour():
    from fastapi.testclient import TestClient

    from services.api.main import app

    account = register_account("Manual Start Tenant")
    with TestClient(app) as client:
        run = client.post("/api/collaborations", headers=_headers(account), json=_body()).json()
        response = client.post(
            f"/api/collaborations/{run['run_id']}/tasks/a/start", headers=_headers(account),
        )
        assert response.status_code == 200
        payload = response.json()
        assert "executing" not in payload
        assert payload["tasks"]["a"]["status"] == "RUNNING"
        assert payload["executions"] == []

        completed = client.post(
            f"/api/collaborations/{run['run_id']}/tasks/a/complete",
            headers=_headers(account), json={"result": {"answer": "manual"}},
        )
        assert completed.status_code == 200
        assert completed.json()["tasks"]["a"]["status"] == "SUCCEEDED"


def test_start_execute_blocked_by_dependency():
    from fastapi.testclient import TestClient

    from services.api.main import app

    account = register_account("Blocked Start Tenant")
    with TestClient(app) as client:
        run = client.post("/api/collaborations", headers=_headers(account), json=_body()).json()
        response = client.post(
            f"/api/collaborations/{run['run_id']}/tasks/b/start?execute=true",
            headers=_headers(account),
        )
        assert response.status_code == 400
        detail = client.get(f"/api/collaborations/{run['run_id']}", headers=_headers(account)).json()
        assert detail["executions"] == []
