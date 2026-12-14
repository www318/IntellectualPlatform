"""再规划时的步骤引用处理（拆分方案 PR 3）。

原来在再规划循环里每轮定义一次两个内嵌函数；它们只依赖入参，外提后可以单独测试。
"""
from __future__ import annotations

from typing import Any

from services.agent_runtime.orchestrator import PLACEHOLDER


def rename_step_refs(value: Any, id_map: dict[str, str]) -> Any:
    """把 ``{旧 step_id.字段}`` 占位符换成新 id。"""
    if isinstance(value, str):
        for old, new in id_map.items():
            value = value.replace("{" + old + ".", "{" + new + ".")
        return value
    if isinstance(value, list):
        return [rename_step_refs(item, id_map) for item in value]
    if isinstance(value, dict):
        return {key: rename_step_refs(item, id_map) for key, item in value.items()}
    return value


def has_external_step_reference(value: Any, step_ids: set[str]) -> bool:
    """占位符引用了本轮之外的步骤 → True（再规划结果无效）。"""
    if isinstance(value, str):
        match = PLACEHOLDER.fullmatch(value)
        if not match:
            return False
        reference = match.group(1) or match.group(2) or ""
        return reference.split(".", 1)[0] not in step_ids
    if isinstance(value, list):
        return any(has_external_step_reference(item, step_ids) for item in value)
    if isinstance(value, dict):
        return any(has_external_step_reference(item, step_ids) for item in value.values())
    return False
