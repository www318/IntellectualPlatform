"""统一能力解析：Skills、MCP、设备与内置工具的有效可用性。

这个模块只回答“当前这个用户、这个 Agent、这条问题，实际能用什么，以及为什么不能”
——它不执行工具、不授予权限。运行开始时的快照用于解释与前端展示；真正调用前仍由
既有 dispatcher / 审批门重新校验，避免授权撤销后的时间窗口。
"""
from __future__ import annotations

import hashlib
import json
import os
import threading
import time
from datetime import UTC, datetime
from typing import Any

from services.agent_runtime import skills as skill_service
from services.agent_runtime.device_tools import online_device_ids

REASON_MESSAGES = {
    "skills_disabled": "服务端技能总开关未开启，本轮不会加载技能",
    "disabled": "能力已停用",
    "draft": "技能尚未发布",
    "archived": "技能已归档",
    "scope_denied": "当前用户或 Agent 不在该技能作用域内",
    "not_found": "指定的能力不存在或不属于当前租户",
    "version_mismatch": "指定的版本与当前可用版本不一致",
    "not_bound": "该工具尚未绑定到当前 Agent",
    "device_offline": "没有提供该工具的设备在线",
    "device_status_unknown": "设备网关不可达，无法确认设备状态",
    "server_inactive": "MCP 服务当前不可用",
    "credential_missing": "MCP 服务凭据引用的环境变量为空",
    "risk_exceeds_policy": "工具风险等级超过本次会话允许的上限",
    "context_budget_truncated": "正文超过上下文预算，已截断",
    "invalid_selection": "技能选择参数无效",
    "missing_tools": "技能声明的必需工具不在当前 Agent 工具策略内",
}

SKILL_MODES = {"auto", "explicit", "off"}
RISK_ORDER = {"LOW": 1, "MEDIUM": 2, "HIGH": 3, "CRITICAL": 4}

DEVICE_CACHE_SECONDS = 5.0
_device_cache: dict[str, tuple[float, set[str] | None]] = {}
_device_cache_lock = threading.Lock()


def _reason(code: str, message: str = "") -> dict[str, str]:
    return {"code": code, "message": message or REASON_MESSAGES.get(code, code)}


def _digest(text: str) -> str:
    return hashlib.sha256((text or "").encode("utf-8")).hexdigest()


def _now() -> str:
    return datetime.now(UTC).isoformat()


def reset_caches() -> None:
    """测试用：清空设备在线状态缓存。"""
    with _device_cache_lock:
        _device_cache.clear()


def _online_devices(tenant_id: str) -> set[str] | None:
    """在线设备集合；网关不可达返回 None，短期缓存避免目录接口反复超时。"""
    now = time.monotonic()
    with _device_cache_lock:
        cached = _device_cache.get(tenant_id)
        if cached and now - cached[0] < DEVICE_CACHE_SECONDS:
            return cached[1]
    try:
        result = online_device_ids(tenant_id)
    except Exception:  # 网关异常不应让能力目录整体失败
        result = None
    with _device_cache_lock:
        _device_cache[tenant_id] = (now, result)
    return result


def _tool_item(row, *, online: set[str] | None, agent_id: str | None, max_risk: str) -> dict[str, Any]:
    reasons: list[dict[str, str]] = []
    transport = str(row["transport"] or "builtin")
    source = {"mcp": "remote_mcp", "device": "device"}.get(transport, "builtin")
    location = "desktop" if transport == "device" else "server"
    risk = str(row["risk_level"] or "HIGH").upper()
    risk = risk if risk in RISK_ORDER else "HIGH"

    if not bool(row["enabled"]):
        reasons.append(_reason("disabled"))

    if transport == "device":
        if online is None:
            reasons.append(_reason("device_status_unknown"))
        elif not online:
            reasons.append(_reason("device_offline"))
    elif transport == "mcp":
        server_status = row["server_status"] if "server_status" in row.keys() else None
        # 'active' 是历史值，'ready' 是状态机的可用态；两者之外（draft/error/disabled）不可用。
        if server_status and str(server_status) not in {"active", "ready"}:
            reasons.append(_reason("server_inactive"))
        auth_env = row["auth_env"] if "auth_env" in row.keys() else ""
        if auth_env and not os.getenv(str(auth_env)):
            reasons.append(_reason("credential_missing"))

    if agent_id and not bool(row["bound"]):
        reasons.append(_reason("not_bound"))
    if RISK_ORDER.get(risk, 4) > RISK_ORDER.get(max_risk, 4):
        reasons.append(_reason("risk_exceeds_policy"))

    requires_approval = bool(row["binding_requires_approval"]) or risk in {"HIGH", "CRITICAL"}
    if reasons:
        status = "unavailable"
    elif requires_approval:
        status = "requires_approval"
    else:
        status = "available"

    try:
        schema = json.loads(row["input_schema_json"] or "{}")
    except (TypeError, ValueError):
        schema = {}
    return {
        "id": str(row["id"]),
        "kind": "tool",
        "name": str(row["name"]),
        "description": str(row["description"] or ""),
        "source": source,
        "location": location,
        "status": status,
        "reasons": reasons,
        "requires_approval": requires_approval,
        "version": str(row["version"] or ""),
        "enabled": bool(row["enabled"]),
        "risk_level": risk,
        "transport": transport,
        "server_id": str(row["server_id"]) if row["server_id"] else None,
        "remote_name": str(row["remote_name"] or ""),
        "endpoint_url": str(row["endpoint_url"] or ""),
        "binding_count": int(row["binding_count"] or 0),
        "input_schema": schema,
    }


def resolve_tools(
    db,
    tenant_id: str,
    *,
    agent_id: str | None = None,
    max_risk: str = "CRITICAL",
) -> list[dict[str, Any]]:
    """租户工具目录，按当前 Agent 绑定与设备/服务状态计算有效状态。"""
    rows = db.execute(
        "SELECT t.id,t.name,t.version,t.description,t.input_schema_json,t.transport,t.remote_name,"
        "t.server_id,t.enabled,t.risk_level,s.status AS server_status,s.auth_env,s.endpoint_url,"
        "b.enabled AS bound,b.requires_approval AS binding_requires_approval,"
        "(SELECT COUNT(*) FROM agent_tool_bindings b2 WHERE b2.tool_id=t.id AND b2.enabled=TRUE) "
        "AS binding_count "
        "FROM tool_definitions t "
        "LEFT JOIN mcp_servers s ON s.id=t.server_id "
        "LEFT JOIN agent_tool_bindings b ON b.tool_id=t.id AND b.agent_id=? AND b.tenant_id=t.tenant_id "
        "WHERE t.tenant_id=? ORDER BY t.name,t.version",
        (agent_id, tenant_id),
    ).fetchall()
    online = _online_devices(tenant_id)
    return [
        _tool_item(row, online=online, agent_id=agent_id, max_risk=max_risk)
        for row in rows
    ]


def _visible_departments(db, tenant_id: str, user_id: str | None) -> set[str]:
    if not user_id:
        return set()
    return {
        str(row["department_id"])
        for row in db.execute(
            "SELECT department_id FROM department_members WHERE tenant_id=? AND user_id=?",
            (tenant_id, user_id),
        ).fetchall()
    }


def _scope_allowed(
    row, user_id: str | None, agent_id: str | None, departments: set[str],
    project_id: str | None = None,
) -> bool:
    scope = str(row["scope"] or "enterprise")
    if scope in {"enterprise", "public"}:
        return True
    if scope == "personal":
        return bool(user_id and row["owner_user_id"] and str(row["owner_user_id"]) == str(user_id))
    if scope == "agent":
        return bool(agent_id and row["agent_id"] and str(row["agent_id"]) == str(agent_id))
    if scope == "department":
        return bool(user_id and row["department_id"] and str(row["department_id"]) in departments)
    if scope == "project":
        return bool(project_id and row["project_id"] and str(row["project_id"]) == str(project_id))
    return False


def _manifest_tools(row) -> list[str]:
    """技能声明的必需工具；只用于兼容性过滤，永不授予权限。"""
    raw = row["manifest_json"] if "manifest_json" in row.keys() else None
    if not raw:
        return []
    try:
        document = json.loads(raw) if isinstance(raw, str) else raw
    except (TypeError, ValueError):
        return []
    if not isinstance(document, dict):
        return []
    value = document.get("required_tools") or document.get("tools") or []
    if isinstance(value, str):
        value = value.split(",")
    if not isinstance(value, (list, tuple, set)):
        return []
    return sorted({str(item).strip() for item in value if str(item).strip()})


def _skill_item(
    row, *, available: bool, reasons: list[dict[str, str]], body: str,
    required_tools: list[str] | None = None,
) -> dict[str, Any]:
    return {
        "id": str(row["id"]),
        "kind": "skill",
        "name": str(row["name"]),
        "description": str(row["description"] or ""),
        "source": "skill",
        "location": "server",
        "status": "available" if available else "unavailable",
        "reasons": reasons,
        "requires_approval": False,
        "version": int(row["version"] or 1),
        "scope": str(row["scope"] or "enterprise"),
        "enabled": bool(row["enabled"]),
        "status_detail": str(row["status"] or "published"),
        "content_digest": _digest(str(row["content"] or "")),
        "truncated": len(body or "") < len(str(row["content"] or "")),
        "required_tools": required_tools or [],
    }


def _pin_to_version(
    db,
    tenant_id: str,
    row,
    item: dict[str, Any],
    wanted: int,
    overrides: dict[str, dict[str, Any]],
) -> bool:
    """把技能钉到不可变历史版本（G1）：成功返回 True，历史缺失返回 False。"""
    pinned = db.execute(
        "SELECT version,content FROM skill_versions "
        "WHERE tenant_id=? AND skill_id=? AND version=? LIMIT 1",
        (tenant_id, str(row["id"]), int(wanted)),
    ).fetchone()
    if pinned is None:
        return False
    content = str(pinned["content"] or "")
    body = content[: skill_service.MAX_BODY_CHARS]
    overrides[str(row["id"])] = {"version": int(pinned["version"] or wanted), "content": content}
    item["version"] = int(pinned["version"] or wanted)
    item["content_digest"] = _digest(content)
    item["truncated"] = len(body) < len(content)
    return True


def _select_explicit(
    db,
    tenant_id: str,
    rows: list[Any],
    items: dict[str, dict[str, Any]],
    skill_ids: list[str],
    skill_versions: dict[str, int],
    selected: list[str],
    overrides: dict[str, dict[str, Any]],
) -> None:
    by_name = {str(row["name"]): row for row in rows}
    for raw in skill_ids:
        skill_id = str(raw or "").strip()
        if not skill_id:
            continue
        row = next((candidate for candidate in rows if str(candidate["id"]) == skill_id), None)
        item = items.get(skill_id)
        if row is None or item is None:
            # 允许用稳定 name 指定；两者都找不到才报 not_found。
            name_row = by_name.get(skill_id)
            if name_row is not None:
                row = name_row
                item = items.get(str(name_row["id"]))
        if row is None or item is None:
            items[f"missing:{skill_id}"] = {
                "id": skill_id,
                "kind": "skill",
                "name": skill_id,
                "description": "",
                "source": "skill",
                "location": "server",
                "status": "unavailable",
                "reasons": [_reason("not_found")],
                "requires_approval": False,
                "version": 0,
            }
            continue
        wanted = skill_versions.get(skill_id)
        if wanted is not None and int(wanted) != int(row["version"] or 1):
            # 版本钉定：回读 skill_versions 的不可变历史快照，保证运行行为可复现；
            # 历史里没有该版本才降级为 version_mismatch。
            if not _pin_to_version(db, tenant_id, row, item, int(wanted), overrides):
                item["status"] = "unavailable"
                item["reasons"].append(_reason("version_mismatch"))
        if item["status"] == "available" and str(row["id"]) not in selected:
            selected.append(str(row["id"]))


def resolve_skills(
    db,
    tenant_id: str,
    *,
    user_id: str | None,
    agent_id: str | None = None,
    question: str = "",
    selection: dict[str, Any] | None = None,
    project_id: str | None = None,
) -> dict[str, Any]:
    """解析技能可见性、选择模式与上下文预算，返回可解释的快照。"""
    selection = selection or {}
    mode = str(selection.get("mode") or "auto")
    if mode not in SKILL_MODES:
        mode = "auto"
    try:
        limit = int(selection.get("limit") or skill_service.DEFAULT_LIMIT)
    except (TypeError, ValueError):
        limit = skill_service.DEFAULT_LIMIT
    limit = min(max(limit, 1), 10)
    skill_ids = [str(item) for item in (selection.get("skill_ids") or []) if str(item).strip()]
    skill_versions = dict(selection.get("skill_versions") or {})

    # G4：Agent 技能绑定——绑定即授权（覆盖 scope 限制），并携带钉定版本。
    bound: dict[str, Any] = {}
    if agent_id:
        for binding in db.execute(
            "SELECT skill_id,version,enabled FROM agent_skill_bindings WHERE tenant_id=? AND agent_id=?",
            (tenant_id, agent_id),
        ).fetchall():
            if not binding["enabled"]:
                continue
            bound[str(binding["skill_id"])] = binding
            try:
                bound_version = int(binding["version"] or 0)
            except (TypeError, ValueError):
                bound_version = 0
            if bound_version > 0:
                skill_versions.setdefault(str(binding["skill_id"]), bound_version)

    global_enabled = skill_service.enabled()
    departments = _visible_departments(db, tenant_id, user_id)
    rows = db.execute(
        "SELECT id,name,description,content,enabled,version,scope,project_id,manifest_json,"
        "status,owner_user_id,agent_id,department_id "
        "FROM skill_definitions WHERE tenant_id=? ORDER BY name LIMIT 500",
        (tenant_id,),
    ).fetchall()
    rows_by_id = {str(row["id"]): row for row in rows}

    items: dict[str, dict[str, Any]] = {}
    selectable: dict[str, Any] = {}
    for row in rows:
        reasons: list[dict[str, str]] = []
        allowed = _scope_allowed(row, user_id, agent_id, departments, project_id)
        if not allowed:
            reasons.append(_reason("scope_denied"))
        if not bool(row["enabled"]):
            reasons.append(_reason("disabled"))
        detail = str(row["status"] or "published")
        if detail == "draft":
            reasons.append(_reason("draft"))
        elif detail == "archived":
            reasons.append(_reason("archived"))
        if not global_enabled:
            reasons.append(_reason("skills_disabled"))
        content = str(row["content"] or "")
        body = content[: skill_service.MAX_BODY_CHARS]
        if len(body) < len(content):
            reasons.append(_reason("context_budget_truncated"))
        available = not reasons
        item = _skill_item(
            row, available=available, reasons=reasons, body=body,
            required_tools=_manifest_tools(row),
        )
        items[str(row["id"])] = item
        if available:
            selectable[str(row["id"])] = row

    # 绑定即授权：解除 scope_denied，让被绑定的技能对该 Agent 可见；
    # 但技能本身 disabled/draft/archived 仍然拦（绑定不能复活被禁用的技能）。
    for bound_id in bound:
        item = items.get(bound_id)
        if item is None:
            continue
        if any(reason.get("code") == "scope_denied" for reason in item["reasons"]):
            item["reasons"] = [reason for reason in item["reasons"] if reason.get("code") != "scope_denied"]
            if not item["reasons"] and item["status"] != "available":
                item["status"] = "available"
                if bound_id in rows_by_id:
                    selectable[bound_id] = rows_by_id[bound_id]

    selected: list[str] = []
    selected_reasons: list[dict[str, str]] = []
    overrides: dict[str, dict[str, Any]] = {}
    if mode == "explicit":
        _select_explicit(db, tenant_id, rows, items, skill_ids, skill_versions, selected, overrides)
        if not skill_ids:
            selected_reasons.append(_reason("invalid_selection", "选择模式为 explicit 但没有指定技能"))
    elif mode == "auto" and global_enabled and question.strip():
        candidates = [
            skill_service.Skill(
                id=str(row["id"]), name=str(row["name"]), description=str(row["description"] or ""),
                body=str(row["content"] or "")[: skill_service.MAX_BODY_CHARS],
            )
            for row in selectable.values()
        ]
        selected = [skill.id for _, skill in skill_service.rank_skills(candidates, question, limit)]

    # 绑定的技能不受选择上限约束：管理员显式装上的就应该加载。
    for bound_id in bound:
        if bound_id in selectable and bound_id not in selected:
            selected.append(bound_id)

    if mode == "off":
        selected_reasons.append(_reason("invalid_selection", "本轮已关闭技能加载"))

    selected_payload = []
    for skill_id in selected:
        row = selectable.get(skill_id)
        if row is None:
            continue
        pinned = overrides.get(skill_id)
        if pinned is None:
            bound_version = skill_versions.get(skill_id)
            if bound_version is not None and int(bound_version) != int(row["version"] or 1):
                if not _pin_to_version(db, tenant_id, row, items.get(skill_id, {}), int(bound_version), overrides):
                    items.setdefault(skill_id, {})["status"] = "unavailable"
                    continue
                pinned = overrides.get(skill_id)
        if pinned is not None:
            content = str(pinned["content"] or "")
            version = int(pinned["version"] or 1)
        else:
            content = str(row["content"] or "")
            version = int(row["version"] or 1)
        selected_payload.append({
            "id": skill_id,
            "name": str(row["name"]),
            "description": str(row["description"] or ""),
            "version": version,
            "content_digest": _digest(content),
            "body": content[: skill_service.MAX_BODY_CHARS],
            "truncated": len(content) > skill_service.MAX_BODY_CHARS,
            "scope": str(row["scope"] or "enterprise"),
            "pinned": pinned is not None,
            "required_tools": _manifest_tools(row),
        })

    return {
        "enabled": global_enabled,
        "mode": mode,
        "limit": limit,
        "items": list(items.values()),
        "selected": selected,
        "selected_skills": selected_payload,
        "reasons": selected_reasons,
    }


def render_selected(skills: list[dict[str, Any]]) -> str:
    """把解析结果渲染成注入上下文的技能段落；与 ``skills.render`` 保持同格式。"""
    if not skills:
        return ""
    parts = ["# 已加载技能", "以下技能与当前问题匹配，回答时必须遵守。"]
    for skill in skills:
        parts.append(
            skill_service.render_skill_entry(
                str(skill.get("name") or ""),
                str(skill.get("body") or ""),
                version=int(skill.get("version") or 1),
                description=str(skill.get("description") or ""),
            )
        )
    return "\n\n".join(parts)


def snapshot_payload(capability: dict[str, Any], *, harness: str = "") -> dict[str, Any]:
    """压成不可变能力快照（G21）：技能版本钉定 + 工具状态与拒绝原因。"""
    skills = capability.get("skills") or {}
    tools = capability.get("tools") or []
    return {
        "generated_at": capability.get("generated_at"),
        "mode": skills.get("mode"),
        "harness": harness,
        "skills": [
            {
                "id": item.get("id"),
                "name": item.get("name"),
                "version": item.get("version"),
                "content_digest": item.get("content_digest"),
                "pinned": bool(item.get("pinned")),
            }
            for item in skills.get("selected_skills") or []
        ],
        "tools": [
            {
                "id": item.get("id"),
                "name": item.get("name"),
                "status": item.get("status"),
                "reasons": [reason.get("code") for reason in item.get("reasons") or []],
            }
            for item in tools
        ],
        "summary": capability.get("summary"),
    }


def _apply_tool_compatibility(skills: dict[str, Any], tools: list[dict[str, Any]]) -> None:
    """技能声明的必需工具缺失时阻断该技能；技能永不反向授予工具。"""
    usable = {
        str(tool.get("name"))
        for tool in tools
        if str(tool.get("status")) in {"available", "requires_approval"}
    }
    blocked: set[str] = set()
    for item in skills.get("items") or []:
        if item.get("kind") != "skill":
            continue
        required = [str(tool) for tool in item.get("required_tools") or []]
        missing = [tool for tool in required if tool not in usable]
        if not missing:
            continue
        blocked.add(str(item.get("id")))
        if not any(reason.get("code") == "missing_tools" for reason in item.get("reasons") or []):
            item.setdefault("reasons", []).append(_reason(
                "missing_tools", f"缺少必需工具：{'、'.join(missing)}",
            ))
        if item.get("status") != "unavailable":
            item["status"] = "unavailable"
    if blocked:
        skills["selected"] = [
            skill_id for skill_id in skills.get("selected") or [] if skill_id not in blocked
        ]
        skills["selected_skills"] = [
            skill for skill in skills.get("selected_skills") or []
            if str(skill.get("id")) not in blocked
        ]


def resolve_capabilities(
    db,
    tenant_id: str,
    user_id: str | None,
    *,
    agent_id: str | None = None,
    question: str = "",
    selection: dict[str, Any] | None = None,
    max_risk: str = "CRITICAL",
    project_id: str | None = None,
) -> dict[str, Any]:
    """技能 + 工具的完整能力快照，供目录接口与运行开始事件复用。"""
    skills = resolve_skills(
        db, tenant_id, user_id=user_id, agent_id=agent_id,
        question=question, selection=selection, project_id=project_id,
    )
    tools = resolve_tools(db, tenant_id, agent_id=agent_id, max_risk=max_risk)
    _apply_tool_compatibility(skills, tools)
    entries = list(skills["items"]) + tools
    summary = {
        "available": sum(1 for item in entries if item["status"] == "available"),
        "requires_approval": sum(1 for item in entries if item["status"] == "requires_approval"),
        "unavailable": sum(1 for item in entries if item["status"] == "unavailable"),
        "skills_selected": len(skills["selected"]),
    }
    return {
        "skills": skills,
        "tools": tools,
        "summary": summary,
        "generated_at": _now(),
    }
