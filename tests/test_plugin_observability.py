"""PLG-12：插件调用观测（真库 + 真子进程）。

一次成功派发必须同时落：tool_executions（plugin_id 归属）、spans
（name=plugin.<key>.<tool>）、traces、metrics 计数；策略拒绝落 failed 的
span 与指标。用量端点把上述聚合回 API。
"""
from __future__ import annotations

import asyncio
import sys
import uuid
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from conftest import issue_token, register_account
from packages.plugin_spec import PluginPackageManifest
from services import metrics
from services.api import database
from services.api.main import app
from services.plugin_platform import gateway, lifecycle, registry
from services.plugin_platform.supervisor import PluginSupervisor

FIXTURE = Path(__file__).with_name("plugin_fixture_app.py")


@pytest.fixture()
def account():
    return register_account("Plugin Observability Tenant")


@pytest.fixture()
def tenant(account):
    return account["user"]["tenant_id"]


@pytest.fixture()
def headers(account):
    token = issue_token(account["user"]["id"], account["user"]["tenant_id"])
    return {"Authorization": f"Bearer {token}"}


@pytest.fixture()
def supervisor(tmp_path):
    return PluginSupervisor(data_dir=tmp_path / "data")


def _installed_plugin(tenant_id: str, key: str, permissions: list[str]) -> str:
    db = database.connect(tenant_id)
    try:
        plugin_id = str(uuid.uuid4())
        db.execute(
            "INSERT INTO plugins(id,tenant_id,key,name,kind,version) "
            "VALUES(?,?,?, 'Obs', 'product', '1.0.0')",
            (plugin_id, tenant_id, key),
        )
        manifest = PluginPackageManifest.from_dict({
            "key": key,
            "name": "Obs",
            "version": "1.0.0",
            "type": "tool",
            "runtime": "process",
            "entrypoint": [sys.executable, str(FIXTURE)],
            "capabilities": [{"type": "tool", "id": f"{key}.echo"}],
            "permissions": permissions,
            "config_schema": {"type": "object", "additionalProperties": True},
            "sandbox": {"max_memory_mb": 512, "max_cpu_seconds": 30},
        })
        registry.register_version(
            db, tenant_id=tenant_id, plugin_id=plugin_id,
            manifest=manifest, digest=manifest.digest(),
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


def test_successful_dispatch_records_execution_span_trace_and_metrics(
    tenant, supervisor,
):
    plugin_id = _installed_plugin(tenant, "acme.obs", ["tool:execute"])

    async def scenario():
        await supervisor.start(tenant, plugin_id)
        try:
            db = database.connect(tenant)
            try:
                gateway.sync_plugin_tools(db, tenant_id=tenant, plugin_id=plugin_id)
            finally:
                db.close()

            gw = gateway.PluginCapabilityGateway(supervisor)
            result = await gw.dispatch(
                tenant_id=tenant, tool="acme.obs.echo",
                arguments={"value": 42}, run_id="", actor="tester",
            )
            # runtime.call_tool 已解包 RPC 的 result 载荷。
            assert result["value"] == 42
            assert result["call_id"]
        finally:
            await supervisor.stop(tenant, plugin_id)

    metrics.reset()
    asyncio.run(scenario())

    db = database.connect(tenant)
    try:
        # 1) tool_executions 带 plugin_id 归属。
        execution = db.execute(
            "SELECT status, tool_name, plugin_id, duration_ms "
            "FROM tool_executions WHERE tenant_id=? AND plugin_id=?",
            (tenant, plugin_id),
        ).fetchone()
        assert execution is not None
        assert execution["status"] == "succeeded"
        assert execution["tool_name"] == "acme.obs.echo"
        assert str(execution["plugin_id"]) == plugin_id
        assert execution["duration_ms"] >= 0

        # 2) span（name=plugin.<key>.<tool>）+ 其所属 trace。
        span = db.execute(
            "SELECT trace_id, name, status, attributes FROM spans "
            "WHERE tenant_id=? AND name=? ORDER BY started_at DESC LIMIT 1",
            (tenant, "plugin.acme.obs.acme.obs.echo"),
        ).fetchone()
        assert span is not None, "每次调用必须落一条 span"
        assert span["status"] == "succeeded"
        trace = db.execute(
            "SELECT status FROM traces WHERE tenant_id=? AND trace_id=?",
            (tenant, span["trace_id"]),
        ).fetchone()
        assert trace is not None
    finally:
        db.close()

    # 3) metrics 计数。
    rendered = metrics.render()
    assert "ipx_plugin_calls_total" in rendered
    assert 'plugin="acme.obs"' in rendered
    assert 'outcome="succeeded"' in rendered


def test_policy_denied_call_records_failed_span_and_metric(tenant):
    """清单未声明 tool:execute：拒绝也要可观测（failed span + 指标）。"""
    plugin_id = _installed_plugin(tenant, "acme.obsdenied", [])
    db = database.connect(tenant)
    try:
        gateway.sync_plugin_tools(db, tenant_id=tenant, plugin_id=plugin_id)
    finally:
        db.close()

    gw = gateway.PluginCapabilityGateway(
        PluginSupervisor(data_dir=Path("/tmp/ipx-obs-deny")),
    )
    metrics.reset()
    with pytest.raises(Exception) as excinfo:
        asyncio.run(gw.dispatch(
            tenant_id=tenant, tool="acme.obsdenied.echo", arguments={},
        ))
    assert "denied" in str(excinfo.value).lower()

    db = database.connect(tenant)
    try:
        span = db.execute(
            "SELECT status FROM spans WHERE tenant_id=? AND name=? "
            "ORDER BY started_at DESC LIMIT 1",
            (tenant, "plugin.acme.obsdenied.acme.obsdenied.echo"),
        ).fetchone()
        assert span is not None
        assert span["status"] == "failed"
    finally:
        db.close()

    rendered = metrics.render()
    assert 'plugin="acme.obsdenied"' in rendered
    assert 'outcome="failed"' in rendered


def test_usage_endpoint_aggregates(account, headers, tenant, supervisor):
    plugin_id = _installed_plugin(tenant, "acme.obsusage", ["tool:execute"])

    async def scenario():
        await supervisor.start(tenant, plugin_id)
        try:
            db = database.connect(tenant)
            try:
                gateway.sync_plugin_tools(
                    db, tenant_id=tenant, plugin_id=plugin_id,
                )
            finally:
                db.close()
            gw = gateway.PluginCapabilityGateway(supervisor)
            await gw.dispatch(
                tenant_id=tenant, tool="acme.obsusage.echo",
                arguments={"value": 1}, actor="tester",
            )
            await gw.dispatch(
                tenant_id=tenant, tool="acme.obsusage.echo",
                arguments={"value": 2}, actor="tester",
            )
        finally:
            await supervisor.stop(tenant, plugin_id)

    asyncio.run(scenario())

    with TestClient(app) as client:
        response = client.get(
            f"/api/plugins/{plugin_id}/usage", headers=headers,
        )
        assert response.status_code == 200, response.text
        usage = response.json()

    assert usage["plugin_id"] == plugin_id
    assert usage["calls"] == 2
    assert usage["errors"] == 0
    assert usage["p50_ms"] >= 0 and usage["p95_ms"] >= usage["p50_ms"]
    assert usage["cost_usd"] == 0
    assert usage["by_tool"] == [
        {"tool": "acme.obsusage.echo", "calls": 2, "errors": 0},
    ]
    assert len(usage["recent_traces"]) == 2
    assert usage["recent_traces"][0]["tool"] == "acme.obsusage.echo"
    assert usage["recent_traces"][0]["status"] == "succeeded"
    assert usage["recent_traces"][0]["trace_id"]

    # 跨租户 404。
    other = register_account("Plugin Observability Other")
    other_headers = {
        "Authorization": f"Bearer {issue_token(other['user']['id'], other['user']['tenant_id'])}",
    }
    with TestClient(app) as client:
        assert client.get(
            f"/api/plugins/{plugin_id}/usage", headers=other_headers,
        ).status_code == 404
