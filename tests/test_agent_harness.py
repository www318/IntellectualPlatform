"""Agent → Harness binding and unsupported-adapter failures."""
from __future__ import annotations

import json

from conftest import register_account


def _account(email: str) -> dict:
    return register_account(tenant_name="Harness Agent Tenant", name="Harness Agent User", email=email)


def _auth(account: dict) -> dict:
    return {"Authorization": f"Bearer {account['access_token']}"}


def _provider_profile(client, headers) -> tuple[str, str]:
    provider = client.post(
        "/api/model-providers",
        headers=headers,
        json={"name": "Provider", "base_url": "https://api.example.test"},
    )
    assert provider.status_code == 201, provider.text
    profile = client.post(
        "/api/model-profiles",
        headers=headers,
        json={"provider_id": provider.json()["id"], "name": "default", "model": "m1"},
    )
    assert profile.status_code == 201, profile.text
    return provider.json()["id"], profile.json()["id"]


def _harness(client, headers, kind: str, name: str = "Native") -> dict:
    response = client.post(
        "/api/harnesses",
        headers=headers,
        json={"name": name, "kind": kind, "version": "1", "capabilities": ["tools"]},
    )
    assert response.status_code == 201, response.text
    return response.json()


def _agent(client, headers, tools: str) -> str:
    response = client.post(
        "/api/agents",
        headers=headers,
        json={"name": "Harness Agent", "tool_ids": [tools]},
    )
    assert response.status_code == 201, response.text
    return response.json()["id"]


def test_agent_binds_harness_and_run_snapshot_records_it():
    from fastapi.testclient import TestClient
    from services.api.database import connect
    from services.api.main import app

    with TestClient(app) as client:
        account = _account("agent-harness@example.test")
        headers = _auth(account)
        _, profile_id = _provider_profile(client, headers)
        harness = _harness(client, headers, "native")
        tools = {row["name"]: row["tool_id"] for row in client.get("/api/tools", headers=headers).json()}
        agent_id = _agent(client, headers, tools["knowledge_search"])

        patched = client.patch(
            f"/api/agents/{agent_id}",
            headers=headers,
            json={
                "harness_id": harness["id"],
                "model_profile_id": profile_id,
                "system_prompt": "Be precise.",
            },
        )
        assert patched.status_code == 200, patched.text
        assert patched.json()["version"] == 2
        config = patched.json()["config"]
        assert config["harness_id"] == harness["id"]
        assert config["model_profile_id"] == profile_id
        assert config["system_prompt"] == "Be precise."

        kb = client.post("/api/knowledge-bases", headers=headers, json={"name": "KB", "description": ""})
        run = client.post(
            f"/api/knowledge-bases/{kb.json()['id']}/agent",
            headers=headers,
            json={"question": "How does deployment work?", "agent_id": agent_id},
        )
        assert run.status_code == 200, run.text

        db = connect(account["user"]["tenant_id"])
        try:
            row = db.execute(
                "SELECT definition_snapshot FROM agent_runs WHERE id=?",
                (run.json()["run_id"],),
            ).fetchone()
            snapshot = row["definition_snapshot"]
            if isinstance(snapshot, str):
                snapshot = json.loads(snapshot)
            assert snapshot["harness_id"] == harness["id"]
            assert snapshot["model_profile_id"] == profile_id
            assert snapshot["system_prompt"] == "Be precise."
        finally:
            db.close()

        events = client.get(
            f"/api/runs/{run.json()['run_id']}/events?format=json", headers=headers,
        ).json()["events"]
        first = events[0]["payload"]
        assert first["harness_id"] == harness["id"]
        assert first["harness_kind"] == "native"


def test_unsupported_or_disabled_harness_fails_before_creating_a_run():
    from fastapi.testclient import TestClient
    from services.api.database import connect
    from services.api.main import app

    with TestClient(app) as client:
        account = _account("agent-harness-fail@example.test")
        headers = _auth(account)
        _, profile_id = _provider_profile(client, headers)
        tools = {row["name"]: row["tool_id"] for row in client.get("/api/tools", headers=headers).json()}
        agent_id = _agent(client, headers, tools["knowledge_search"])
        kb = client.post("/api/knowledge-bases", headers=headers, json={"name": "KB", "description": ""})

        # 非 native Harness 必须有可执行命令；否则注册阶段就拒绝，避免
        # 创建出永远无法执行的配置。
        codex = client.post(
            "/api/harnesses",
            headers=headers,
            json={"name": "Codex", "kind": "codex", "version": "1", "capabilities": ["tools"]},
        )
        assert codex.status_code == 422
        assert "command" in codex.text

        native = _harness(client, headers, "native", "Native Disabled")
        assert client.patch(
            f"/api/harnesses/{native['id']}", headers=headers, json={"enabled": False},
        ).status_code == 200
        assert client.patch(
            f"/api/agents/{agent_id}",
            headers=headers,
            json={"harness_id": native["id"]},
        ).status_code == 200
        disabled = client.post(
            f"/api/knowledge-bases/{kb.json()['id']}/agent",
            headers=headers,
            json={"question": "Run with disabled", "agent_id": agent_id},
        )
        assert disabled.status_code == 400
        assert "停用" in disabled.text

        db = connect(account["user"]["tenant_id"])
        try:
            count = db.execute(
                "SELECT COUNT(*) AS n FROM agent_runs WHERE question=?",
                ("Run with disabled",),
            ).fetchone()["n"]
            assert count == 0
        finally:
            db.close()
