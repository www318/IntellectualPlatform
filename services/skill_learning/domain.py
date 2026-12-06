"""Skill 学习领域的纯函数：内容指纹、候选去重键、JSON 规整。

这里不访问数据库、不调用模型。版本指纹与去重键必须能被规则复算，
所以只有规范化后的字段参与计算，字段顺序与空值处理都显式固定。
"""
from __future__ import annotations

import hashlib
import json
from typing import Any, Iterable

#: 候选来源类型；与 ``skill_candidate_sources.source_type`` 的词表一致。
SOURCE_TYPES = ("run", "team_run", "delivery", "experience_session")


def _text(value: Any) -> str:
    return "" if value is None else str(value)


def required_tools(value: Any) -> list[str]:
    """规范化工具声明：去空白、去重、稳定排序。"""
    if value is None:
        return []
    if isinstance(value, str):
        items: Iterable[Any] = value.split(",")
    elif isinstance(value, (list, tuple, set)):
        items = value
    else:
        return []
    return sorted({str(item).strip() for item in items if str(item).strip()})


def canonical_document(
    *,
    name: str,
    description: str = "",
    content: str = "",
    scope: str = "enterprise",
    project_id: str | None = None,
    tools: Any = None,
) -> dict[str, Any]:
    """版本指纹的规范字段集合（冻结，改动即视为新算法）。"""
    return {
        "name": _text(name),
        "description": _text(description),
        "content": _text(content),
        "scope": _text(scope) or "enterprise",
        "project_id": _text(project_id) or None,
        "required_tools": required_tools(tools),
    }


def content_hash(
    *,
    name: str,
    description: str = "",
    content: str = "",
    scope: str = "enterprise",
    project_id: str | None = None,
    tools: Any = None,
) -> str:
    """``sha256(canonical_json)``；同内容重复计算结果稳定。"""
    document = canonical_document(
        name=name, description=description, content=content,
        scope=scope, project_id=project_id, tools=tools,
    )
    encoded = json.dumps(
        document, sort_keys=True, ensure_ascii=False, separators=(",", ":")
    )
    return hashlib.sha256(encoded.encode("utf-8")).hexdigest()


def candidate_dedupe_key(kind: str, *, subject: str = "", project_id: str | None = None) -> str:
    """候选去重键。

    同一项目里同一种可复用流程只产生一个候选，多个来源都挂到它下面；
    项目是隔离维度，所以项目 ID 必须参与去重，避免两个项目互相覆盖。
    """
    payload = json.dumps(
        {
            "kind": _text(kind),
            "subject": _text(subject),
            "project_id": _text(project_id) or None,
        },
        sort_keys=True,
        ensure_ascii=False,
        separators=(",", ":"),
    )
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def json_list(value: Any) -> list:
    if value is None:
        return []
    if isinstance(value, list):
        return value
    if isinstance(value, str):
        try:
            parsed = json.loads(value)
        except ValueError:
            return []
        return parsed if isinstance(parsed, list) else []
    return []


def render_steps(steps: Iterable[Any]) -> str:
    """把结构化步骤渲染成正文；没有结构化步骤时返回空串。"""
    lines: list[str] = []
    for index, step in enumerate(steps, start=1):
        if isinstance(step, dict):
            action = _text(step.get("action") or step.get("tool"))
        else:
            action = _text(step)
        if action:
            lines.append(f"{index}. {action}")
    return "\n".join(lines)
