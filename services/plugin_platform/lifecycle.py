"""插件生命周期状态机（PLG-05）。

``plugins.state``（V124）的**唯一写入口**：installer、runtime supervisor、
gateway 都必须经 ``transition`` 落状态，不允许各自 UPDATE——否则三处各写
各的，状态会互相覆盖。

设计约束：

* 迁移表是显式的，未列出的迁移一律非法（fail-closed）；
* 迁移到同状态是幂等 no-op，不是错误（对齐 control_plane/transitions.py）；
* 乐观并发：``UPDATE ... WHERE state=<from>``，rowcount=0 说明有人抢先迁移，
  重读当前状态再判定——绝不盲目覆盖；
* 每次真实迁移写审计 ``plugin.transition``。
"""
from __future__ import annotations

import json
from enum import Enum
from typing import Mapping

from services.api.audit_log import record_event


class PluginState(str, Enum):
    REGISTERED = "registered"      # 已登记，未安装
    VALIDATING = "validating"      # 安装校验中
    INSTALLED = "installed"        # 已安装，未运行
    STARTING = "starting"          # 运行时启动中
    RUNNING = "running"            # 健康运行
    DEGRADED = "degraded"          # 运行但健康检查失败/部分能力不可用
    STOPPING = "stopping"          # 停止中
    STOPPED = "stopped"            # 已停止（保留安装）
    FAILED = "failed"              # 安装/启动失败
    UNINSTALLING = "uninstalling"  # 卸载中
    UNINSTALLED = "uninstalled"    # 已卸载（终态，可重新登记）


class IllegalTransition(RuntimeError):
    """当前状态不允许迁移到目标状态。"""

    def __init__(self, current: PluginState | None, target: PluginState,
                 allowed: tuple[PluginState, ...]) -> None:
        self.current = current
        self.target = target
        self.allowed = allowed
        if current is None:
            super().__init__(f"plugin not found; cannot transition to {target.value!r}")
        else:
            super().__init__(
                f"cannot transition plugin from {current.value!r} to {target.value!r}"
                + (f"; allowed: {[s.value for s in allowed]}" if allowed else "")
            )


#: 显式迁移表：current → 允许的 successors。
TRANSITIONS: Mapping[PluginState, frozenset[PluginState]] = {
    PluginState.REGISTERED: frozenset({
        PluginState.VALIDATING, PluginState.UNINSTALLING,
    }),
    PluginState.VALIDATING: frozenset({
        PluginState.INSTALLED, PluginState.FAILED, PluginState.UNINSTALLING,
    }),
    PluginState.INSTALLED: frozenset({
        PluginState.STARTING, PluginState.VALIDATING, PluginState.UNINSTALLING,
    }),
    PluginState.STARTING: frozenset({
        PluginState.RUNNING, PluginState.DEGRADED, PluginState.STOPPING,
        PluginState.FAILED,
    }),
    PluginState.RUNNING: frozenset({
        PluginState.DEGRADED, PluginState.STOPPING, PluginState.FAILED,
    }),
    PluginState.DEGRADED: frozenset({
        PluginState.RUNNING, PluginState.STOPPING, PluginState.FAILED,
    }),
    PluginState.STOPPING: frozenset({
        PluginState.STOPPED, PluginState.FAILED,
    }),
    PluginState.STOPPED: frozenset({
        PluginState.STARTING, PluginState.VALIDATING, PluginState.UNINSTALLING,
    }),
    PluginState.FAILED: frozenset({
        PluginState.STARTING, PluginState.VALIDATING, PluginState.UNINSTALLING,
    }),
    PluginState.UNINSTALLING: frozenset({
        PluginState.UNINSTALLED, PluginState.FAILED,
    }),
    # 卸载后允许重新登记同一 key（新安装周期）。
    PluginState.UNINSTALLED: frozenset({PluginState.REGISTERED}),
}


def can_transition(current: PluginState, target: PluginState) -> bool:
    if current is target:
        return True  # 幂等 no-op
    return target in TRANSITIONS.get(current, frozenset())


def allowed_targets(current: PluginState) -> tuple[PluginState, ...]:
    return tuple(sorted(TRANSITIONS.get(current, frozenset()),
                        key=lambda state: state.value))


def transition(
    db, *, tenant_id: str, plugin_id: str, to: PluginState,
    actor: str = "system", reason: str = "",
) -> PluginState:
    """把插件迁移到 ``to``；返回迁移后的状态（幂等 no-op 返回原状态）。"""
    if not isinstance(to, PluginState):
        to = PluginState(str(to))
    row = db.execute(
        "SELECT state FROM plugins WHERE id=? AND tenant_id=?",
        (plugin_id, tenant_id),
    ).fetchone()
    if not row:
        raise IllegalTransition(None, to, ())
    current = PluginState(row["state"])
    if current is to:
        return current
    if not can_transition(current, to):
        raise IllegalTransition(current, to, allowed_targets(current))

    # 乐观并发：只有 state 仍是 from 时才写入；被抢先则重读再判定。
    result = db.execute(
        "UPDATE plugins SET state=?, updated_at=now() "
        "WHERE id=? AND tenant_id=? AND state=?",
        (to.value, plugin_id, tenant_id, current.value),
    )
    if result.rowcount == 0:
        fresh = db.execute(
            "SELECT state FROM plugins WHERE id=? AND tenant_id=?",
            (plugin_id, tenant_id),
        ).fetchone()
        fresh_state = PluginState(fresh["state"]) if fresh else current
        if fresh_state is to:
            return to
        raise IllegalTransition(fresh_state, to, allowed_targets(fresh_state))

    record_event(
        db, tenant_id=tenant_id, user_id=None,
        action="plugin.transition", resource_type="plugin",
        resource_id=plugin_id,
        details={"from": current.value, "to": to.value, "actor": actor,
                 "reason": reason},
    )
    db.commit()
    return to


def get_state(db, tenant_id: str, plugin_id: str) -> PluginState | None:
    row = db.execute(
        "SELECT state FROM plugins WHERE id=? AND tenant_id=?",
        (plugin_id, tenant_id),
    ).fetchone()
    if not row:
        return None
    return PluginState(row["state"])


def init_state(db, tenant_id: str, plugin_id: str) -> None:
    """确保 state 列存在显式值（V124 默认 registered 已覆盖，防御旧数据）。"""
    db.execute(
        "UPDATE plugins SET state='registered' "
        "WHERE id=? AND tenant_id=? AND (state IS NULL OR state='')",
        (plugin_id, tenant_id),
    )
    db.commit()
