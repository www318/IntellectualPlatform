"""PLG-07 Capability Gateway（真库 + 真子进程）。

覆盖：工具目录同步、未启用插件工具不可见、跨租户不可派发、
派发落 tool_executions、插件崩溃时报错、L1 hooks 转换、禁用后目录收敛。
"""
from __future__ import annotations

import asyncio
import json
import sys
import uuid
from pathlib import Path

import pytest

from packages.plugin_spec import PluginPackageManifest
from services.api import database
from services.plugin_platform import gateway, lifecycle, registry
from services.plugin_platform.supervisor import PluginSupervisor

FIXTURE = Path(__file__).with_name("plugin_fixture_app.py")

MANIFEST = {
    "key": "acme.gw",
    "name": "Gateway Demo",
    "version": "1.0.0",
    "type": "tool",
    "runtime": "process",
    "entrypoint": [sys.executable, str(FIXTURE)],
    "capabilities": [
        {
            "type": "tool",
            "id": "acme.gw.echo",
            "description": "echo arguments",
            "inputSchema": {
                "type": "object",
                "additionalProperties": False,
                "properties": {"value": {}},
            },
            "side_effects": False,
        },
        {"type": "tool", "id": "acme.gw.other"},
    ],
    "permissions": ["tool:read", "tool:execute"],
    "hooks": [
        {"event": "tool.pre_invoke", "effect": "observe", "tool": "*"},
    ],
    "config_schema": {"type": "object", "additionalProperties": True},
    "sandbox": {"max_memory_mb": 512, "max_cpu_seconds": 30},
}


@pytest.fixture()
def tenant():
    from conftest import register_account

    return register_account("Plugin Gateway Tenant")["user"]["tenant_id"]


def _ready_plugin(tenant_id: str, *, enabled: bool = True,
                  manifest: dict | None = None) -> str:
    db = database.connect(tenant_id)
    try:
        plugin_id = str(uuid.uuid4())
        db.execute(
            "INSERT INTO plugins(id,tenant_id,key,name,kind,version,enabled) "
            "VALUES(?,?, 'acme.gw', 'GW', 'product', '1.0.0', ?)",
            (plugin_id, tenant_id, enabled),
        )
        spec = PluginPackageManifest.from_dict(manifest or MANIFEST)
        registry.register_version(
            db, tenant_id=tenant_id, plugin_id=plugin_id,
            manifest=spec, digest=spec.digest(),
        )
        registry.mark_status(
            db, tenant_id=tenant_id, plugin_id=plugin_id,
            version="1.0.0", status="installed",
        )
        lifecycle.transition(
            db, tenant_id=tenant_id, plugin_id=plugin_id,
            to=lifecycle.PluginState.VALIDATING,
        )
        lifecycle.transition(
            db, tenant_id=tenant_id, plugin_id=plugin_id,
            to=lifecycle.PluginState.INSTALLED,
        )
        db.commit()
        return plugin_id
    finally:
        db.close()


@pytest.fixture()
def gw(tmp_path):
    return PluginSupervisor(data_dir=tmp_path / "data")


def test_sync_populates_tool_directory(tenant):
    plugin_id = _ready_plugin(tenant)
    db = database.connect(tenant)
    try:
        synced = gateway.sync_plugin_tools(db, tenant_id=tenant,
                                           plugin_id=plugin_id)
        rows = db.execute(
            "SELECT name, source, transport, input_schema_json, risk_level, "
            "       enabled, remote_name "
            "FROM tool_definitions WHERE tenant_id=? AND plugin_id=? "
            "ORDER BY name",
            (tenant, plugin_id),
        ).fetchall()
    finally:
        db.close()

    assert sorted(synced) == ["acme.gw.echo", "acme.gw.other"]
    assert len(rows) == 2
    echo = next(row for row in rows if row["name"] == "acme.gw.echo")
    assert echo["source"] == "plugin"
    assert echo["transport"] == "plugin"
    assert echo["enabled"] is True
    assert echo["remote_name"] == "echo"   # 派发时用的插件内短名
    schema = echo["input_schema_json"]
    if isinstance(schema, str):
        schema = json.loads(schema)
    assert schema["additionalProperties"] is False
    assert "value" in schema["properties"]
    other = next(row for row in rows if row["name"] == "acme.gw.other")
    # 未提供 inputSchema 的能力兜底为关闭式 schema。
    other_schema = other["input_schema_json"]
    if isinstance(other_schema, str):
        other_schema = json.loads(other_schema)
    assert other_schema["additionalProperties"] is False


def test_sync_is_idempotent(tenant):
    plugin_id = _ready_plugin(tenant)
    db = database.connect(tenant)
    try:
        first = gateway.sync_plugin_tools(db, tenant_id=tenant,
                                          plugin_id=plugin_id)
        second = gateway.sync_plugin_tools(db, tenant_id=tenant,
                                           plugin_id=plugin_id)
        count = db.execute(
            "SELECT COUNT(*) AS n FROM tool_definitions "
            "WHERE tenant_id=? AND plugin_id=?",
            (tenant, plugin_id),
        ).fetchone()
    finally:
        db.close()
    assert first == second
    assert int(count["n"]) == 2


def test_disabled_plugin_tools_disabled_in_directory(tenant):
    plugin_id = _ready_plugin(tenant, enabled=False)
    db = database.connect(tenant)
    try:
        synced = gateway.sync_plugin_tools(db, tenant_id=tenant,
                                           plugin_id=plugin_id)
        # 禁用插件：不产出工具。
        assert synced == []
        # 先在启用状态下产出，再禁用 → 已有行被禁用。
        db.execute("UPDATE plugins SET enabled=true WHERE id=?", (plugin_id,))
        db.commit()
        gateway.sync_plugin_tools(db, tenant_id=tenant, plugin_id=plugin_id)
        db.execute("UPDATE plugins SET enabled=false WHERE id=?", (plugin_id,))
        db.commit()
        gateway.sync_plugin_tools(db, tenant_id=tenant, plugin_id=plugin_id)
        rows = db.execute(
            "SELECT enabled FROM tool_definitions WHERE tenant_id=? "
            "AND plugin_id=?",
            (tenant, plugin_id),
        ).fetchall()
    finally:
        db.close()
    assert rows and all(row["enabled"] is False for row in rows)


def test_dispatch_records_execution(tenant, gw):
    plugin_id = _ready_plugin(tenant)
    db = database.connect(tenant)
    try:
        gateway.sync_plugin_tools(db, tenant_id=tenant, plugin_id=plugin_id)
    finally:
        db.close()

    g = gateway.PluginCapabilityGateway(gw)

    async def scenario():
        await gw.start(tenant, plugin_id)
        try:
            result = await g.dispatch(
                tenant_id=tenant, tool="acme.gw.echo",
                arguments={"value": "hello"}, run_id="run-1",
                trace_id="trace-1", actor="tester",
            )
            assert result["value"] == "hello"
        finally:
            await gw.stop(tenant, plugin_id)

    asyncio.run(scenario())

    db = database.connect(tenant)
    try:
        row = db.execute(
            "SELECT status, tool_name, plugin_id, run_id, duration_ms, "
            "       arguments_json, result_json "
            "FROM tool_executions WHERE tenant_id=? ORDER BY created_at DESC "
            "LIMIT 1",
            (tenant,),
        ).fetchone()
    finally:
        db.close()
    assert row["status"] == "succeeded"
    assert row["tool_name"] == "acme.gw.echo"
    assert str(row["plugin_id"]) == plugin_id
    assert row["duration_ms"] >= 0
    args = row["arguments_json"]
    if isinstance(args, str):
        args = json.loads(args)
    assert args["value"] == "hello"


def test_dispatch_unknown_tool_rejected(tenant, gw):
    g = gateway.PluginCapabilityGateway(gw)

    async def scenario():
        with pytest.raises(gateway.GatewayError) as excinfo:
            await g.dispatch(tenant_id=tenant, tool="acme.nope",
                             arguments={})
        assert excinfo.value.code == "tool_not_found"

    asyncio.run(scenario())


def test_dispatch_when_not_running_rejected(tenant, gw):
    plugin_id = _ready_plugin(tenant)
    db = database.connect(tenant)
    try:
        gateway.sync_plugin_tools(db, tenant_id=tenant, plugin_id=plugin_id)
    finally:
        db.close()
    g = gateway.PluginCapabilityGateway(gw)

    async def scenario():
        with pytest.raises(gateway.GatewayError) as excinfo:
            await g.dispatch(tenant_id=tenant, tool="acme.gw.echo",
                             arguments={})
        assert excinfo.value.code == "not_running"

    asyncio.run(scenario())


def test_cross_tenant_tool_not_dispatchable(tenant):
    from conftest import register_account

    other = register_account("Other Gateway Tenant")["user"]["tenant_id"]
    plugin_id = _ready_plugin(tenant)
    db = database.connect(tenant)
    try:
        gateway.sync_plugin_tools(db, tenant_id=tenant, plugin_id=plugin_id)
    finally:
        db.close()

    # 另一租户的网关（带租户过滤的 _resolve）查不到该工具 → 派发被拒。
    gw_other = PluginSupervisor(data_dir=Path("/tmp/ipx-gw-cross"))
    g = gateway.PluginCapabilityGateway(gw_other)
    other_db = database.connect(other)
    try:
        resolved = g._resolve(other_db, other, "acme.gw.echo")
    finally:
        other_db.close()
    assert resolved is None


def test_dispatch_failure_records_failed_execution(tenant, gw):
    plugin_id = _ready_plugin(tenant)
    db = database.connect(tenant)
    try:
        gateway.sync_plugin_tools(db, tenant_id=tenant, plugin_id=plugin_id)
    finally:
        db.close()
    g = gateway.PluginCapabilityGateway(gw)

    async def scenario():
        await gw.start(tenant, plugin_id)
        try:
            instance = gw.active_instance(
                database.connect(tenant), tenant, plugin_id,
            )
            # 杀掉插件制造调用失败。
            import os
            import signal

            os.killpg(os.getpgid(instance.pid), signal.SIGKILL)
            await asyncio.sleep(0.3)
            with pytest.raises(gateway.GatewayError) as excinfo:
                await g.dispatch(tenant_id=tenant, tool="acme.gw.echo",
                                 arguments={"x": 1})
            assert excinfo.value.code == "plugin_call_failed"
        finally:
            await gw.stop(tenant, plugin_id)

    asyncio.run(scenario())

    db = database.connect(tenant)
    try:
        row = db.execute(
            "SELECT status, error FROM tool_executions "
            "WHERE tenant_id=? ORDER BY created_at DESC LIMIT 1",
            (tenant,),
        ).fetchone()
    finally:
        db.close()
    assert row["status"] == "failed"
    assert row["error"]


def test_hooks_for_returns_l1_runtime(tenant):
    plugin_id = _ready_plugin(tenant)
    g = gateway.PluginCapabilityGateway(
        PluginSupervisor(data_dir=Path("/tmp/ipx-gw-hooks")),
    )
    runtime = g.hooks_for(tenant, plugin_id)
    assert runtime is not None
    assert len(runtime.plugins) == 1
    hooks = runtime.plugins[0].hooks
    assert len(hooks) == 1
    assert hooks[0].event == "tool.pre_invoke"
    assert hooks[0].effect == "observe"


def test_hooks_for_disabled_plugin_returns_none(tenant):
    plugin_id = _ready_plugin(tenant, enabled=False)
    g = gateway.PluginCapabilityGateway(
        PluginSupervisor(data_dir=Path("/tmp/ipx-gw-hooks2")),
    )
    assert g.hooks_for(tenant, plugin_id) is None


def test_hooks_for_unknown_plugin_returns_none(tenant):
    g = gateway.PluginCapabilityGateway(
        PluginSupervisor(data_dir=Path("/tmp/ipx-gw-hooks3")),
    )
    assert g.hooks_for(tenant, str(uuid.uuid4())) is None


def test_list_tools_via_rpc(tenant, gw):
    plugin_id = _ready_plugin(tenant)
    g = gateway.PluginCapabilityGateway(gw)

    async def scenario():
        await gw.start(tenant, plugin_id)
        try:
            tools = await g.list_tools(tenant, plugin_id)
            names = {item["name"] for item in tools}
            assert {"echo", "sleep"} <= names
        finally:
            await gw.stop(tenant, plugin_id)

    asyncio.run(scenario())
