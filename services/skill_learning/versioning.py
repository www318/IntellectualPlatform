"""不可变技能版本的写入辅助：内容指纹、父版本与验证状态。

所有创建 ``skill_versions`` 的路径都走 :func:`snapshot`，避免版本元数据
（hash / parent / validation）在不同入口出现漂移。已发布版本不可改写由
V146 的数据库触发器兜底，这里只保证新版本写对。
"""
from __future__ import annotations

import json
import uuid
from typing import Any, Mapping

from services.skill_learning import domain


def _manifest_tools(manifest_json: Any) -> list[str]:
    if not manifest_json:
        return []
    if isinstance(manifest_json, str):
        try:
            manifest_json = json.loads(manifest_json)
        except ValueError:
            return []
    if not isinstance(manifest_json, dict):
        return []
    return domain.required_tools(
        manifest_json.get("required_tools") or manifest_json.get("tools")
    )


def skill_required_tools(db, tenant_id: str, skill_id: str) -> list[str]:
    row = db.execute(
        "SELECT manifest_json FROM skill_definitions WHERE tenant_id=? AND id=?",
        (tenant_id, skill_id),
    ).fetchone()
    return _manifest_tools(row["manifest_json"]) if row else []


def previous_version_id(db, tenant_id: str, skill_id: str, version: int) -> str | None:
    if int(version) <= 1:
        return None
    row = db.execute(
        "SELECT id FROM skill_versions WHERE tenant_id=? AND skill_id=? AND version=?",
        (tenant_id, skill_id, int(version) - 1),
    ).fetchone()
    return str(row["id"]) if row else None


def snapshot(
    db,
    tenant_id: str,
    row: Mapping[str, Any],
    *,
    change_note: str = "",
    actor_id: str | None = None,
    validation_status: str = "passed",
    required_tools: list[str] | None = None,
) -> str:
    """追加一个不可变版本，返回版本 ID。

    ``row`` 至少包含 id/version/name/description/content/enabled/scope/status/source；
    owner/agent/department/project 可缺省。
    """
    skill_id = str(row["id"])
    version = int(row["version"])
    project_id = str(row["project_id"]) if row.get("project_id") else None
    tools = (
        domain.required_tools(required_tools)
        if required_tools is not None
        else skill_required_tools(db, tenant_id, skill_id)
    )
    digest = domain.content_hash(
        name=str(row["name"]),
        description=str(row.get("description") or ""),
        content=str(row["content"]),
        scope=str(row.get("scope") or "enterprise"),
        project_id=project_id,
        tools=tools,
    )
    version_id = str(uuid.uuid4())
    db.execute(
        "INSERT INTO skill_versions("
        "id,tenant_id,skill_id,version,name,description,content,enabled,scope,project_id,"
        "owner_user_id,agent_id,department_id,status,source,change_note,created_by,"
        "content_hash,parent_version_id,validation_status,required_tools"
        ") VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
        (
            version_id, tenant_id, skill_id, version, row["name"],
            row.get("description") or "", row["content"], bool(row.get("enabled", True)),
            row.get("scope") or "enterprise", project_id,
            row.get("owner_user_id"), row.get("agent_id"), row.get("department_id"),
            row.get("status") or "published", row.get("source") or "manual",
            (change_note or "")[:500], actor_id, digest,
            previous_version_id(db, tenant_id, skill_id, version), validation_status,
            tools,
        ),
    )
    # 每个新版本都留下一次静态验证记录；失败不会回滚版本写入，但会如实标记。
    from services.skill_learning import evaluation

    evaluation.record(
        db, tenant_id, skill_id, version,
        evaluator_id=actor_id, note="auto validation on version creation",
    )
    return version_id
