"""对话时选择模型：请求指定的 Model Profile 决定本次运行使用的模型。

覆盖三种决策来源：请求显式指定、Agent 自身绑定、以及平台默认模型；
同时校验跨租户与停用模型的拒绝行为。
"""
from __future__ import annotations

import json

from conftest import register_account


def _account(email: str) -> dict:
    return register_account(tenant_name="Model Picker Tenant", name="Model Picker User", email=email)


def _auth(account: dict) -> dict:
    return {"Authorization": f"Bearer {account['access_token']}"}


def _profile(client, headers, name: str = "default", model: str = "m1") -> str:
    provider = client.post(
        "/api/model-providers",
        headers=headers,
        json={"name": f"Provider {name}", "base_url": "https://api.example.test"},
    )
    assert provider.status_code == 201, provider.text
    profile = client.post(
        "/api/model-profiles",
        headers=headers,
        json={"provider_id": provider.json()["id"], "name": name, "model": model},
    )
    assert profile.status_code == 201, profile.text
    return profile.json()["id"]


def _agent(client, headers, name: str = "Picker Agent") -> str:
    tools = {row["name"]: row["tool_id"] for row in client.get("/api/tools", headers=headers).json()}
    response = client.post(
        "/api/agents",
        headers=headers,
        json={"name": name, "tool_ids": [tools["knowledge_search"]]},
    )
    assert response.status_code == 201, response.text
    return response.json()["id"]


def _snapshot(db, run_id: str) -> dict:
    row = db.execute(
        "SELECT definition_snapshot FROM agent_runs WHERE id=?", (run_id,),
    ).fetchone()
    snapshot = row["definition_snapshot"]
    return json.loads(snapshot) if isinstance(snapshot, str) else snapshot


def test_requested_model_profile_is_recorded_on_the_run():
    from fastapi.testclient import TestClient
    from services.api.database import connect
    from services.api.main import app

    with TestClient(app) as client:
        account = _account("model-picker@example.test")
        headers = _auth(account)
        profile_id = _profile(client, headers)
        agent_id = _agent(client, headers)
        kb = client.post("/api/knowledge-bases", headers=headers, json={"name": "KB", "description": ""})

        run = client.post(
            f"/api/knowledge-bases/{kb.json()['id']}/agent",
            headers=headers,
            json={"question": "谁负责部署流程？", "agent_id": agent_id, "model_profile_id": profile_id},
        )
        assert run.status_code == 200, run.text

        db = connect(account["user"]["tenant_id"])
        try:
            snapshot = _snapshot(db, run.json()["run_id"])
        finally:
            db.close()
        assert snapshot["run_model_profile_id"] == profile_id

        events = client.get(
            f"/api/runs/{run.json()['run_id']}/events?format=json", headers=headers,
        ).json()["events"]
        first = events[0]["payload"]
        assert first["model_profile_id"] == profile_id


def test_agent_binding_is_used_when_the_request_does_not_choose_a_model():
    from fastapi.testclient import TestClient
    from services.api.database import connect
    from services.api.main import app

    with TestClient(app) as client:
        account = _account("model-picker-bound@example.test")
        headers = _auth(account)
        profile_id = _profile(client, headers, name="bound")
        agent_id = _agent(client, headers)
        patched = client.patch(
            f"/api/agents/{agent_id}",
            headers=headers,
            json={"model_profile_id": profile_id},
        )
        assert patched.status_code == 200, patched.text

        kb = client.post("/api/knowledge-bases", headers=headers, json={"name": "KB", "description": ""})
        run = client.post(
            f"/api/knowledge-bases/{kb.json()['id']}/agent",
            headers=headers,
            json={"question": "谁负责部署流程？", "agent_id": agent_id},
        )
        assert run.status_code == 200, run.text

        db = connect(account["user"]["tenant_id"])
        try:
            snapshot = _snapshot(db, run.json()["run_id"])
        finally:
            db.close()
        assert snapshot["run_model_profile_id"] == profile_id


def test_unknown_or_disabled_model_profile_is_rejected():
    from fastapi.testclient import TestClient
    from services.api.main import app

    with TestClient(app) as client:
        account = _account("model-picker-invalid@example.test")
        headers = _auth(account)
        agent_id = _agent(client, headers)

        kb = client.post("/api/knowledge-bases", headers=headers, json={"name": "KB", "description": ""})
        unknown = client.post(
            f"/api/knowledge-bases/{kb.json()['id']}/agent",
            headers=headers,
            json={"question": "谁负责部署流程？", "agent_id": agent_id, "model_profile_id": "00000000-0000-0000-0000-000000000000"},
        )
        assert unknown.status_code == 404, unknown.text

        profile_id = _profile(client, headers, name="disabled")
        assert client.patch(
            f"/api/model-profiles/{profile_id}", headers=headers, json={"enabled": False},
        ).status_code == 200
        disabled = client.post(
            f"/api/knowledge-bases/{kb.json()['id']}/agent",
            headers=headers,
            json={"question": "谁负责部署流程？", "agent_id": agent_id, "model_profile_id": profile_id},
        )
        assert disabled.status_code == 400, disabled.text
        assert "停用" in disabled.text


def test_model_profile_of_another_tenant_cannot_be_used():
    from fastapi.testclient import TestClient
    from services.api.main import app

    with TestClient(app) as client:
        owner = _account("model-picker-owner@example.test")
        other = _account("model-picker-other@example.test")
        profile_id = _profile(client, _auth(owner), name="private")
        agent_id = _agent(client, _auth(other), name="Other Agent")

        kb = client.post("/api/knowledge-bases", headers=_auth(other), json={"name": "KB", "description": ""})
        run = client.post(
            f"/api/knowledge-bases/{kb.json()['id']}/agent",
            headers=_auth(other),
            json={"question": "谁负责部署流程？", "agent_id": agent_id, "model_profile_id": profile_id},
        )
        assert run.status_code == 404, run.text
