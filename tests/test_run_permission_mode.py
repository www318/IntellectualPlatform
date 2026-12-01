"""Run permission modes: stored on the run, carried by events, enforced by policy."""
from __future__ import annotations

from services.agent_runtime.approval_gate import needs_approval


def _headers(account: dict) -> dict:
    return {"Authorization": f"Bearer {account['access_token']}"}


def _kb(client, account) -> str:
    created = client.post("/api/knowledge-bases", headers=_headers(account), json={"name": "权限知识库"})
    assert created.status_code == 201, created.text
    return created.json()["id"]


def test_permission_mode_matrix():
    # default: HIGH and CRITICAL pause, but a binding-level flag pauses anything.
    assert needs_approval("HIGH", False, "default") is True
    assert needs_approval("CRITICAL", False, "default") is True
    assert needs_approval("LOW", True, "default") is True
    assert needs_approval("MEDIUM", True, "default") is True
    assert needs_approval("MEDIUM", False, "default") is False
    # auto: only critical tools still ask a person.
    assert needs_approval("HIGH", False, "auto") is False
    assert needs_approval("CRITICAL", False, "auto") is True
    assert needs_approval("LOW", True, "auto") is True, "explicit binding approval is not relaxed"
    assert needs_approval("MEDIUM", True, "auto") is True, "explicit device approval is not relaxed"
    # read_only never reaches the gate: non-LOW is rejected by the executor.
    assert needs_approval("HIGH", False, "read_only") is False


def test_read_only_run_is_clamped_to_low_risk_tools():
    from fastapi.testclient import TestClient

    from conftest import register_account
    from services.api import database
    from services.api.main import app

    account = register_account("Read Only Tenant")
    with TestClient(app) as client:
        kb_id = _kb(client, account)
        response = client.post(
            f"/api/knowledge-bases/{kb_id}/agent",
            headers=_headers(account),
            json={"question": "只读模式下能做什么？", "permission_mode": "read_only"},
        )
        assert response.status_code == 200, response.text
        run_id = response.json()["run_id"]

        detail = client.get(f"/api/agent/runs/{run_id}", headers=_headers(account))
        assert detail.status_code == 200
        assert detail.json()["permission_mode"] == "read_only"

        db = database.connect(account["user"]["tenant_id"])
        try:
            row = db.execute(
                "SELECT permission_mode,max_risk_level,allowed_tools FROM agent_runs WHERE id=?",
                (run_id,),
            ).fetchone()
        finally:
            db.close()
        assert row["permission_mode"] == "read_only"
        assert row["max_risk_level"] == "LOW"
        assert row["allowed_tools"] is not None

        events = client.get(
            f"/api/runs/{run_id}/events?format=json", headers=_headers(account)
        ).json()
        assert events["events"]
        started = events["events"][0]
        assert started["event_type"] == "execution.run.started"
        assert started["payload"]["permission_mode"] == "read_only"


def test_permission_mode_survives_the_run_index_and_rejects_unknown_values():
    from fastapi.testclient import TestClient

    from conftest import register_account
    from services.api.main import app

    account = register_account("Auto Mode Tenant")
    with TestClient(app) as client:
        kb_id = _kb(client, account)
        response = client.post(
            f"/api/knowledge-bases/{kb_id}/agent",
            headers=_headers(account),
            json={"question": "自动执行", "permission_mode": "auto"},
        )
        assert response.status_code == 200, response.text
        run_id = response.json()["run_id"]

        runs = client.get("/api/runs?limit=10", headers=_headers(account)).json()
        summary = next(item for item in runs if item["id"] == run_id)
        assert summary["permission_mode"] == "auto"
        assert client.get(f"/api/runs/{run_id}", headers=_headers(account)).json()["permission_mode"] == "auto"

        invalid = client.post(
            f"/api/knowledge-bases/{kb_id}/agent",
            headers=_headers(account),
            json={"question": "x", "permission_mode": "root"},
        )
        assert invalid.status_code == 422
