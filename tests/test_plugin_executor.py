"""Plugin L1 hook 在生产执行链（make_executor）上的集成验证。

与 unit/test_plugin_runtime.py 不同，这里走的是 services/agent_runtime/execution.py
的真实 execute 闭包：审批门 → plugin pre-hook → transport 分派 → plugin post-hook。
"""
from __future__ import annotations

import asyncio
import json
import uuid

import pytest

from conftest import register_account
from services.agent_runtime.execution import make_executor
from services.agent_runtime.orchestrator import PlanStep, TransientToolError
from packages.plugin_runtime import HookSpec, PluginManifest, PluginRuntime


def _tool_schema() -> dict:
    return {"type": "object", "properties": {}, "additionalProperties": False}


def _insert_tool(db, tenant_id: str, name: str, risk_level: str = "LOW") -> str:
    tool_id = str(uuid.uuid4())
    db.execute(
        "INSERT INTO tool_definitions(id,tenant_id,name,version,description,input_schema_json,transport,risk_level) "
        "VALUES(?,?,?,'1.0.0','test tool',?,'builtin',?)",
        (tool_id, tenant_id, name, json.dumps(_tool_schema()), risk_level),
    )
    db.commit()
    return tool_id


def _identity(account: dict, agent_id: str = "") -> dict:
    return {
        "tenant_id": account["user"]["tenant_id"],
        "user_id": account["user"]["id"],
        "agent_id": agent_id,
    }


def test_plugin_deny_hook_blocks_execution_before_transport():
    from services.api import database

    account = register_account("Plugin Deny Tenant")
    tenant_id = account["user"]["tenant_id"]
    db = database.connect(tenant_id)
    try:
        agent_id = database.seed_agent_platform(db, tenant_id, account["user"]["id"])
        _insert_tool(db, tenant_id, "erp.update")
        plugins = PluginRuntime([
            PluginManifest(
                key="acme.freeze", name="Freeze", version="1.0.0",
                permissions=("tool:execute",),
                hooks=(HookSpec(event="tool.pre_invoke", effect="deny",
                                tool="erp.update", message="frozen"),),
            ),
        ])
        executor = make_executor(db, tenant_id, _identity(account, agent_id), "secret", plugins=plugins)
        step = PlanStep(step_id="s1", tool="erp.update", arguments={})
        with pytest.raises(TransientToolError) as exc:
            asyncio.run(executor(step, {}))
        assert exc.value.reason == "plugin_denied"
        assert "frozen" in str(exc.value)
    finally:
        db.close()


def test_plugin_observe_hook_writes_audit_and_executes():
    from services.api import database

    account = register_account("Plugin Observe Tenant")
    tenant_id = account["user"]["tenant_id"]
    db = database.connect(tenant_id)
    try:
        agent_id = database.seed_agent_platform(db, tenant_id, account["user"]["id"])
        _insert_tool(db, tenant_id, "erp.update")
        plugins = PluginRuntime([
            PluginManifest(
                key="acme.observer", name="Observer", version="1.0.0",
                permissions=("tool:read",),
                hooks=(
                    HookSpec(event="tool.pre_invoke", effect="observe",
                             tool="erp.update", message="pre watched"),
                    HookSpec(event="tool.post_invoke", effect="observe",
                             tool="erp.update", message="post watched"),
                ),
            ),
        ])
        executor = make_executor(
            db, tenant_id, _identity(account, agent_id), "secret",
            builtin_handler=lambda name, args: {"ok": True}, plugins=plugins,
        )
        step = PlanStep(step_id="s1", tool="erp.update", arguments={})
        result = asyncio.run(executor(step, {}))
        assert result == {"ok": True}
        db.commit()  # 生产链路由 durable_executor 提交；这里直连需要手动提交。
        rows = db.execute(
            "SELECT action, details FROM audit_logs WHERE tenant_id=? AND resource_type='plugin' "
            "ORDER BY created_at",
            (tenant_id,),
        ).fetchall()
        assert len(rows) == 2
        assert {row["action"] for row in rows} == {"plugin.observe"}
    finally:
        db.close()


def test_fail_closed_plugin_declaration_fails_run_clearly():
    """绕过 API 直接落库的非法插件声明必须让 run fail-closed，并给出清晰错误。"""
    from fastapi.testclient import TestClient

    from services.api import database
    from services.api.main import app

    account = register_account("Fail Closed Tenant")
    tenant_id = account["user"]["tenant_id"]
    headers = {"Authorization": f"Bearer {account['access_token']}"}
    with TestClient(app) as client:
        kb = client.post("/api/knowledge-bases", headers=headers, json={"name": "KB"})
        assert kb.status_code == 201, kb.text
        kb_id = kb.json()["id"]

        # 非法声明：tool.post_invoke 阶段不允许 deny（清单校验会拒绝）。
        db = database.connect(tenant_id)
        try:
            db.execute(
                "INSERT INTO plugins(id,tenant_id,key,name,kind,version,description,enabled,config,permissions_json,hooks_json) "
                "VALUES(?,?,?,?,?,?,?,?,?,?,?)",
                (str(uuid.uuid4()), tenant_id, "bad.plugin", "Bad Plugin", "product", "1.0.0", "",
                 True, {}, ["tool:execute"],
                 [{"event": "tool.post_invoke", "effect": "deny", "tool": "*"}]),
            )
            db.commit()
        finally:
            db.close()

        resp = client.post(
            f"/api/knowledge-bases/{kb_id}/agent", headers=headers, json={"question": "测试"},
        )
        assert resp.status_code == 500, resp.text
        assert "插件声明非法" in resp.json()["detail"]
