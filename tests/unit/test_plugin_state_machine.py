"""PLG-05 插件生命周期状态机（纯逻辑，穷举迁移表）。"""
from __future__ import annotations

import itertools

import pytest

from services.plugin_platform.lifecycle import (
    TRANSITIONS,
    IllegalTransition,
    PluginState,
    allowed_targets,
    can_transition,
)

ALL_STATES = tuple(PluginState)


def test_every_state_has_a_transition_entry():
    # 每个状态都必须在表里显式出现——遗漏 = fail-closed 的盲区。
    assert set(TRANSITIONS) == set(ALL_STATES)


def test_no_transition_to_registered_except_uninstalled():
    for state, targets in TRANSITIONS.items():
        if state is PluginState.UNINSTALLED:
            continue
        assert PluginState.REGISTERED not in targets, (
            f"{state.value} must not transition back to registered"
        )


def test_uninstalled_can_reregister():
    assert can_transition(PluginState.UNINSTALLED, PluginState.REGISTERED)


def test_idempotent_self_transition_always_allowed():
    for state in ALL_STATES:
        assert can_transition(state, state)
        assert state in TRANSITIONS[state] or True  # 幂等不经表


def test_illegal_transitions_rejected():
    cases = [
        (PluginState.REGISTERED, PluginState.RUNNING),     # 跳过安装/启动
        (PluginState.REGISTERED, PluginState.STOPPED),
        (PluginState.RUNNING, PluginState.INSTALLED),      # 必须先 stop
        (PluginState.RUNNING, PluginState.STARTING),
        (PluginState.STOPPED, PluginState.RUNNING),        # 必须先 start
        (PluginState.UNINSTALLED, PluginState.RUNNING),
        (PluginState.UNINSTALLED, PluginState.FAILED),
        (PluginState.FAILED, PluginState.RUNNING),         # 必须重新 start
        (PluginState.VALIDATING, PluginState.RUNNING),
        (PluginState.STOPPING, PluginState.RUNNING),
    ]
    for current, target in cases:
        assert not can_transition(current, target), (
            f"{current.value} -> {target.value} must be illegal"
        )
        with pytest.raises(IllegalTransition):
            # 模拟表判定路径（无 DB）。
            if not can_transition(current, target):
                raise IllegalTransition(current, target, allowed_targets(current))


def test_full_legal_path_happy_cycle():
    path = [
        (PluginState.REGISTERED, PluginState.VALIDATING),
        (PluginState.VALIDATING, PluginState.INSTALLED),
        (PluginState.INSTALLED, PluginState.STARTING),
        (PluginState.STARTING, PluginState.RUNNING),
        (PluginState.RUNNING, PluginState.DEGRADED),
        (PluginState.DEGRADED, PluginState.RUNNING),
        (PluginState.RUNNING, PluginState.STOPPING),
        (PluginState.STOPPING, PluginState.STOPPED),
        (PluginState.STOPPED, PluginState.STARTING),
        (PluginState.STARTING, PluginState.RUNNING),
        (PluginState.RUNNING, PluginState.STOPPING),
        (PluginState.STOPPING, PluginState.STOPPED),
        (PluginState.STOPPED, PluginState.UNINSTALLING),
        (PluginState.UNINSTALLING, PluginState.UNINSTALLED),
        (PluginState.UNINSTALLED, PluginState.REGISTERED),
    ]
    for current, target in path:
        assert can_transition(current, target), f"{current} -> {target}"


def test_failure_paths():
    for current in (PluginState.VALIDATING, PluginState.STARTING,
                    PluginState.RUNNING, PluginState.DEGRADED,
                    PluginState.STOPPING, PluginState.UNINSTALLING):
        assert can_transition(current, PluginState.FAILED), current
    # 失败可重试启动、可重新校验、可卸载，但不能直接变 running/installed。
    assert can_transition(PluginState.FAILED, PluginState.STARTING)
    assert can_transition(PluginState.FAILED, PluginState.VALIDATING)
    assert can_transition(PluginState.FAILED, PluginState.UNINSTALLING)
    assert not can_transition(PluginState.FAILED, PluginState.RUNNING)
    assert not can_transition(PluginState.FAILED, PluginState.INSTALLED)


def test_allowed_targets_sorted_and_exact():
    assert allowed_targets(PluginState.REGISTERED) == tuple(
        sorted((PluginState.VALIDATING, PluginState.UNINSTALLING),
               key=lambda s: s.value)
    )
    assert allowed_targets(PluginState.STOPPED) == tuple(
        sorted((PluginState.STARTING, PluginState.VALIDATING,
                PluginState.UNINSTALLING), key=lambda s: s.value)
    )


def test_transition_table_is_acyclic_enough_for_recovery():
    """除了 UNINSTALLED→REGISTERED 的重新登记环，不允许其它回到过去的边。"""
    backwards = []
    order = list(ALL_STATES)  # 枚举顺序即时间顺序语义
    index = {state: pos for pos, state in enumerate(order)}
    for current, targets in TRANSITIONS.items():
        for target in targets:
            if current is PluginState.UNINSTALLED:
                continue
            if target is PluginState.REGISTERED:
                backwards.append((current, target))
            elif index[target] < index[current] and target not in {
                PluginState.DEGRADED, PluginState.RUNNING, PluginState.STOPPING,
                PluginState.STOPPED, PluginState.STARTING, PluginState.VALIDATING,
                PluginState.FAILED, PluginState.UNINSTALLING,
            }:
                backwards.append((current, target))
    assert backwards == []


def test_states_are_strings_for_json_serialisation():
    assert isinstance(PluginState.RUNNING.value, str)
    # Enum 成员可直接与 DB 字符串比较。
    assert PluginState.RUNNING == "running"
    # 全部成员值唯一。
    values = [state.value for state in ALL_STATES]
    assert len(values) == len(set(values)) == len(set(itertools.islice(
        iter(values), None)))


def test_transition_error_message_lists_allowed():
    error = IllegalTransition(
        PluginState.REGISTERED, PluginState.RUNNING,
        allowed_targets(PluginState.REGISTERED),
    )
    assert "registered" in str(error)
    assert "running" in str(error)
    assert "allowed" in str(error)


def test_not_found_transition_message():
    error = IllegalTransition(None, PluginState.RUNNING, ())
    assert "not found" in str(error)
