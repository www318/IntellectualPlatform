"""Builtin Agent presets: seeding, read-only guards, duplication and prompt wiring."""
from __future__ import annotations

import json
import uuid

from conftest import register_account
from services.agent_runtime.presets import BUILTIN_AGENT_PRESETS
from services.api import database
from services.model_gateway.client import ChatResult
from services.model_gateway.planner import make_llm_planner

TENANT = str(uuid.uuid4())
TOOL_NAMES = (
    "workspace_list", "workspace_read", "workspace_write",
    "local_list_dir", "local_read_file", "local_search_files",
    "local_run_command", "knowledge_search", "compare_versions", "ask_user",
)


def _db():
    database.initialize()
    connection = database.connect()
    connection.execute("INSERT INTO tenants(id,name,slug) VALUES(?, 'T', ?)", (TENANT, TENANT))
    for name in TOOL_NAMES:
        connection.execute(
            "INSERT INTO tool_definitions(id,tenant_id,name,version,description,input_schema_json,"
            "transport,risk_level) VALUES(?,?,?,'1.0.0','',?,'builtin','LOW')",
            (str(uuid.uuid4()), TENANT, name, json.dumps({"type": "object"})),
        )
    connection.commit()
    return connection


def _bound(db) -> dict[str, dict[str, bool]]:
    rows = db.execute(
        "SELECT a.name AS agent, t.name AS tool, b.requires_approval "
        "FROM agent_tool_bindings b "
        "JOIN agent_definitions a ON a.id=b.agent_id "
        "JOIN tool_definitions t ON t.id=b.tool_id "
        "WHERE a.tenant_id=?",
        (TENANT,),
    ).fetchall()
    result: dict[str, dict[str, bool]] = {}
    for row in rows:
        result.setdefault(row["agent"], {})[row["tool"]] = bool(row["requires_approval"])
    return result


def test_seed_builtin_agents_is_idempotent_and_scopes_tools():
    db = _db()
    database.seed_builtin_agents(db, TENANT, None)
    database.seed_builtin_agents(db, TENANT, None)

    rows = db.execute(
        "SELECT name,max_steps,system_prompt,is_builtin FROM agent_definitions "
        "WHERE tenant_id=? ORDER BY name",
        (TENANT,),
    ).fetchall()
    assert [row["name"] for row in rows] == sorted(p.name for p in BUILTIN_AGENT_PRESETS)
    assert all(row["is_builtin"] and row["system_prompt"] for row in rows)

    bound = _bound(db)
    explorer = bound["Code Explorer"]
    assert "workspace_read" in explorer
    assert "workspace_write" not in explorer
    assert "local_run_command" not in explorer

    architect = bound["Plan Architect"]
    assert "workspace_write" not in architect
    assert "ask_user" in architect

    coder = bound["Workspace Coder"]
    assert coder["workspace_write"] is True
    assert coder["local_run_command"] is True
    assert coder["workspace_read"] is False


def test_seed_creates_idempotent_fix_loop_team():
    """BRT-13：新租户补种内置修复闭环 Team（QA supervisor + Coder member）。"""
    db = _db()
    database.seed_builtin_agents(db, TENANT, None)
    database.seed_builtin_agents(db, TENANT, None)

    team = db.execute(
        "SELECT id,supervisor_agent_id FROM agent_teams WHERE tenant_id=? AND name=?",
        (TENANT, "Browser QA Fix Loop"),
    ).fetchone()
    assert team is not None
    members = db.execute(
        "SELECT a.name AS agent, m.role FROM agent_team_members m "
        "JOIN agent_definitions a ON a.id=m.agent_id "
        "WHERE m.team_id=? ORDER BY m.ordinal",
        (team["id"],),
    ).fetchall()
    assert [(row["agent"], row["role"]) for row in members] == [
        ("Browser QA", "supervisor"), ("Workspace Coder", "member"),
    ]
    teams = db.execute(
        "SELECT COUNT(*) AS n FROM agent_teams WHERE tenant_id=?", (TENANT,),
    ).fetchone()
    assert int(teams["n"]) == 1


def test_builtin_agents_are_read_only_and_duplicable():
    from fastapi.testclient import TestClient
    from services.api.main import app

    with TestClient(app) as client:
        account = register_account(
            tenant_name="Builtin Tenant", name="Admin", email="builtin@example.test",
        )
        bearer = {"Authorization": f"Bearer {account['access_token']}"}
        agents = client.get("/api/agents", headers=bearer).json()
        builtin = {row["name"]: row for row in agents if row["is_builtin"]}
        assert {"Code Explorer", "Plan Architect", "Workspace Coder"} <= set(builtin)

        agent_id = builtin["Code Explorer"]["id"]
        patched = client.patch(
            f"/api/agents/{agent_id}", headers=bearer, json={"description": "edited"},
        )
        assert patched.status_code == 403
        assert "只读" in patched.json()["detail"]

        tools = {row["name"]: row["tool_id"] for row in client.get("/api/tools", headers=bearer).json()}
        bound = client.put(
            f"/api/agents/{agent_id}/tools/{tools['workspace_write']}",
            headers=bearer, json={"enabled": True, "requires_approval": False},
        )
        assert bound.status_code == 403

        created = client.post(f"/api/agents/{agent_id}/duplicate", headers=bearer)
        assert created.status_code == 201, created.text
        copy_id = created.json()["id"]
        config = client.get(f"/api/agents/{copy_id}/config", headers=bearer).json()
        assert config["is_builtin"] is False
        assert config["system_prompt"] == client.get(
            f"/api/agents/{agent_id}/config", headers=bearer,
        ).json()["system_prompt"]

        editable = client.patch(
            f"/api/agents/{copy_id}", headers=bearer, json={"description": "custom"},
        )
        assert editable.status_code == 200, editable.text


class CapturingClient:
    model = "fake-planner"

    def __init__(self) -> None:
        self.system_prompt = ""

    def complete(self, messages, **kwargs):
        self.system_prompt = messages[0]["content"]
        return ChatResult(text=json.dumps({"steps": []}), model=self.model, latency_ms=3)


def test_agent_system_prompt_is_layered_under_the_platform_prompt():
    db = _db()
    client = CapturingClient()
    planner = make_llm_planner(
        db, TENANT, client=client, system_prompt="你是代码探索 Agent：只读调查。",
    )
    planner("帮我看看鉴权逻辑", [])

    assert "agent" in client.system_prompt.lower() or "规划" in client.system_prompt
    assert "【Agent 角色】" in client.system_prompt
    assert "你是代码探索 Agent：只读调查。" in client.system_prompt
