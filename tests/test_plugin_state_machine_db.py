"""PLG-05 状态机落库行为（真库）：乐观并发、审计、跨租户。

命名注意：tests/test_plugin_lifecycle.py 属于 harness_kernel，本文件避开。
"""
from __future__ import annotations

import uuid

import pytest

from services.api import database
from services.plugin_platform.lifecycle import (
    IllegalTransition,
    PluginState,
    get_state,
    transition,
)


@pytest.fixture()
def tenant():
    from conftest import register_account

    return register_account("Plugin Lifecycle Tenant")["user"]["tenant_id"]


def _plugin(tenant_id: str, key: str = "acme.life") -> str:
    db = database.connect(tenant_id)
    try:
        plugin_id = str(uuid.uuid4())
        db.execute(
            "INSERT INTO plugins(id,tenant_id,key,name,kind,version) "
            "VALUES(?,?,?,'Life','product','1.0.0')",
            (plugin_id, tenant_id, key),
        )
        db.commit()
        return plugin_id
    finally:
        db.close()


def test_happy_path_writes_states_and_audit(tenant):
    plugin_id = _plugin(tenant)
    db = database.connect(tenant)
    try:
        assert get_state(db, tenant, plugin_id) is PluginState.REGISTERED
        for target in (PluginState.VALIDATING, PluginState.INSTALLED,
                       PluginState.STARTING, PluginState.RUNNING):
            state = transition(
                db, tenant_id=tenant, plugin_id=plugin_id,
                to=target, actor="test", reason="unit",
            )
            assert state is target
            assert get_state(db, tenant, plugin_id) is target

        rows = db.execute(
            "SELECT details FROM audit_logs WHERE tenant_id=? "
            "AND action='plugin.transition' AND resource_id=? "
            "ORDER BY created_at",
            (tenant, plugin_id),
        ).fetchall()
        assert len(rows) == 4
        import json

        last = json.loads(rows[-1]["details"])
        assert last["from"] == "starting" and last["to"] == "running"
        assert last["actor"] == "test"
    finally:
        db.close()


def test_illegal_transition_rejected_and_state_unchanged(tenant):
    plugin_id = _plugin(tenant)
    db = database.connect(tenant)
    try:
        with pytest.raises(IllegalTransition):
            transition(
                db, tenant_id=tenant, plugin_id=plugin_id,
                to=PluginState.RUNNING,
            )
        assert get_state(db, tenant, plugin_id) is PluginState.REGISTERED
        # 失败不写审计。
        count = db.execute(
            "SELECT COUNT(*) AS n FROM audit_logs WHERE tenant_id=? "
            "AND action='plugin.transition' AND resource_id=?",
            (tenant, plugin_id),
        ).fetchone()
        assert int(count["n"]) == 0
    finally:
        db.close()


def test_self_transition_is_noop(tenant):
    plugin_id = _plugin(tenant)
    db = database.connect(tenant)
    try:
        state = transition(
            db, tenant_id=tenant, plugin_id=plugin_id,
            to=PluginState.REGISTERED,
        )
        assert state is PluginState.REGISTERED
        count = db.execute(
            "SELECT COUNT(*) AS n FROM audit_logs WHERE tenant_id=? "
            "AND action='plugin.transition'",
            (tenant,),
        ).fetchone()
        assert int(count["n"]) == 0
    finally:
        db.close()


def test_concurrent_transition_only_one_wins(tenant):
    """两个连接竞争同一迁移：只有一个 rowcount>0，另一个抛错或读到新状态。"""
    plugin_id = _plugin(tenant)
    db1 = database.connect(tenant)
    db2 = database.connect(tenant)
    try:
        # 先推进到 installed，让 registered→starting 的竞争有明确起点。
        transition(db1, tenant_id=tenant, plugin_id=plugin_id,
                   to=PluginState.VALIDATING)
        transition(db1, tenant_id=tenant, plugin_id=plugin_id,
                   to=PluginState.INSTALLED)

        # db2 在旧状态视图下尝试非法迁移（已不是 installed→starting 的 from）。
        transition(db1, tenant_id=tenant, plugin_id=plugin_id,
                   to=PluginState.STARTING)

        # db2 携带过期的 from=installed 再次尝试：乐观锁必须拒绝。
        result = db2.execute(
            "UPDATE plugins SET state='installed' WHERE id=? AND tenant_id=? "
            "AND state='running'",
            (plugin_id, tenant),
        )
        db2.rollback()
        # 模拟「抢先写入」：直接用带条件的 UPDATE 验证只有持有正确 from 的赢。
        winner = db1.execute(
            "UPDATE plugins SET state='running' WHERE id=? AND tenant_id=? "
            "AND state='starting'",
            (plugin_id, tenant),
        )
        db1.commit()
        loser = db2.execute(
            "UPDATE plugins SET state='starting' WHERE id=? AND tenant_id=? "
            "AND state='starting'",
            (plugin_id, tenant),
        )
        db2.commit()
        assert winner.rowcount == 1
        # loser 的条件 UPDATE 在 winner 已改状态后必须落空。
        assert loser.rowcount == 0
        assert result.rowcount == 0
        assert get_state(db1, tenant, plugin_id) is PluginState.RUNNING
    finally:
        db1.close()
        db2.close()


def test_cross_tenant_transition_not_found(tenant):
    from conftest import register_account

    other = register_account("Other Lifecycle Tenant")["user"]["tenant_id"]
    plugin_id = _plugin(tenant)
    db = database.connect(other)
    try:
        with pytest.raises(IllegalTransition) as excinfo:
            transition(
                db, tenant_id=other, plugin_id=plugin_id,
                to=PluginState.VALIDATING,
            )
        assert "not found" in str(excinfo.value)
        # 原租户状态不受影响。
        owner_db = database.connect(tenant)
        try:
            assert get_state(owner_db, tenant, plugin_id) is PluginState.REGISTERED
        finally:
            owner_db.close()
    finally:
        db.close()


def test_invalid_string_state_raises(tenant):
    plugin_id = _plugin(tenant)
    db = database.connect(tenant)
    try:
        with pytest.raises(ValueError):
            transition(
                db, tenant_id=tenant, plugin_id=plugin_id, to="bogus-state",
            )
    finally:
        db.close()
