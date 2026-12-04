"""PLG-06 supervisor（真库 + 真子进程）：启停落库、状态机推进、重复 start 幂等。"""
from __future__ import annotations

import asyncio
import sys
import uuid
from pathlib import Path

import pytest

from packages.plugin_spec import PluginPackageManifest
from services.api import database
from services.plugin_platform import lifecycle, registry
from services.plugin_platform.supervisor import PluginSupervisor

FIXTURE = Path(__file__).with_name("plugin_fixture_app.py")


@pytest.fixture()
def tenant():
    from conftest import register_account

    return register_account("Plugin Supervisor Tenant")["user"]["tenant_id"]


def _installed_plugin(tenant_id: str) -> str:
    db = database.connect(tenant_id)
    try:
        plugin_id = str(uuid.uuid4())
        db.execute(
            "INSERT INTO plugins(id,tenant_id,key,name,kind,version) "
            "VALUES(?,?, 'acme.svctest', 'Svc', 'product', '1.0.0')",
            (plugin_id, tenant_id),
        )
        manifest = PluginPackageManifest.from_dict({
            "key": "acme.svctest",
            "name": "Svc",
            "version": "1.0.0",
            "type": "tool",
            "runtime": "process",
            "entrypoint": [sys.executable, str(FIXTURE)],
            "permissions": [],
            "config_schema": {"type": "object", "additionalProperties": True},
            "sandbox": {"max_memory_mb": 512, "max_cpu_seconds": 30},
        })
        version = registry.register_version(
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
        assert version["version"] == "1.0.0"
        return plugin_id
    finally:
        db.close()


@pytest.fixture()
def supervisor(tmp_path):
    return PluginSupervisor(data_dir=tmp_path / "data")


def test_start_stop_persists_instance_and_lifecycle(tenant, supervisor):
    plugin_id = _installed_plugin(tenant)

    async def scenario():
        instance = await supervisor.start(tenant, plugin_id)
        assert instance.state == "ready"
        assert instance.pid
        health = await supervisor.health(tenant, plugin_id)
        assert health.ready is True

        # 重复 start 幂等：返回已有实例，不重复拉起。
        again = await supervisor.start(tenant, plugin_id)
        assert again.id == instance.id

        await supervisor.stop(tenant, plugin_id)
        return instance

    instance = asyncio.run(scenario())

    db = database.connect(tenant)
    try:
        row = db.execute(
            "SELECT state FROM plugin_runtime_instances WHERE id=?",
            (instance.id,),
        ).fetchone()
        assert row["state"] == "stopped"
        assert lifecycle.get_state(db, tenant, plugin_id) is \
            lifecycle.PluginState.STOPPED
        # 启动过程留下的状态迁移审计。
        transitions = db.execute(
            "SELECT details FROM audit_logs WHERE tenant_id=? "
            "AND action='plugin.transition' AND resource_id=?",
            (tenant, plugin_id),
        ).fetchall()
        import json

        pairs = [
            (json.loads(item["details"])["from"],
             json.loads(item["details"])["to"])
            for item in transitions
        ]
        assert ("installed", "starting") in pairs
        assert ("starting", "running") in pairs
        assert ("stopping", "stopped") in pairs
    finally:
        db.close()


def test_health_failure_marks_degraded(tenant, supervisor):
    plugin_id = _installed_plugin(tenant)

    async def scenario():
        instance = await supervisor.start(tenant, plugin_id)
        # 直接杀掉插件进程模拟崩溃。
        import os
        import signal

        os.killpg(os.getpgid(instance.pid), signal.SIGKILL)
        await asyncio.sleep(0.3)
        health = await supervisor.health(tenant, plugin_id)
        assert health.ready is False
        assert health.error
        await supervisor.stop(tenant, plugin_id)  # 清理终态

    asyncio.run(scenario())

    db = database.connect(tenant)
    try:
        row = db.execute(
            "SELECT last_error FROM plugin_runtime_instances "
            "WHERE tenant_id=? AND plugin_id=? ORDER BY created_at DESC LIMIT 1",
            (tenant, plugin_id),
        ).fetchone()
        assert row and row["last_error"]
    finally:
        db.close()


def test_start_without_installed_version_fails(tenant, supervisor):
    db = database.connect(tenant)
    try:
        plugin_id = str(uuid.uuid4())
        db.execute(
            "INSERT INTO plugins(id,tenant_id,key,name,kind,version) "
            "VALUES(?,?, 'acme.noversion', 'NoVer', 'product', '1.0.0')",
            (plugin_id, tenant),
        )
        db.commit()
    finally:
        db.close()

    async def scenario():
        from services.plugin_platform.supervisor import SupervisorError

        with pytest.raises(SupervisorError, match="no installed version"):
            await supervisor.start(tenant, plugin_id)

    asyncio.run(scenario())


def test_unknown_plugin_raises(tenant, supervisor):
    async def scenario():
        from services.plugin_platform.supervisor import SupervisorError

        with pytest.raises(SupervisorError, match="not found"):
            await supervisor.start(tenant, str(uuid.uuid4()))

    asyncio.run(scenario())


def test_cross_tenant_cannot_see_instance(tenant):
    from conftest import register_account

    other = register_account("Other Supervisor Tenant")["user"]["tenant_id"]
    plugin_id = _installed_plugin(tenant)
    supervisor = PluginSupervisor(data_dir=Path("/tmp/ipx-svc-test"))

    async def scenario():
        await supervisor.start(tenant, plugin_id)
        try:
            # 另一租户查询：无实例。
            db = database.connect(other)
            try:
                assert PluginSupervisor.active_instance(
                    db, other, plugin_id,
                ) is None
            finally:
                db.close()
        finally:
            await supervisor.stop(tenant, plugin_id)

    asyncio.run(scenario())
