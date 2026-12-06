"""候选来源映射：一个 Skill Candidate 可以由多个 Run / Delivery 共同贡献。

约束（E2E-06-05-03）：

* 同一来源只能关联同一候选一次（数据库唯一键 + 幂等插入）；
* 来源必须属于当前租户；跨租户查询在 RLS 下不可见，统一按“不存在”拒绝；
* 项目级候选的所有来源必须解析出同一个 ``project_id``；
* 来源的 ``project_id`` 由服务端解析，客户端传值只用于一致性校验。
"""
from __future__ import annotations

import uuid
from typing import Any

from services.skill_learning import domain

#: 来源类型 → 判定存在性的查询。项目 ID 用第二个查询解析。
_EXISTS: dict[str, str] = {
    "run": "SELECT id FROM agent_runs WHERE tenant_id=? AND id=?",
    "team_run": "SELECT id FROM agent_team_runs WHERE tenant_id=? AND id=?",
    "delivery": "SELECT id FROM change_review_sessions WHERE tenant_id=? AND id=?",
    "experience_session": "SELECT id FROM experience_events WHERE tenant_id=? AND session_id=? LIMIT 1",
}

_PROJECT: dict[str, str] = {
    "run": "SELECT project_id FROM agent_runs WHERE tenant_id=? AND id=?",
    "team_run": "SELECT project_id FROM agent_team_runs WHERE tenant_id=? AND id=?",
    "delivery": (
        "SELECT project_id FROM experience_events "
        "WHERE tenant_id=? AND session_id=? AND project_id IS NOT NULL LIMIT 1"
    ),
    "experience_session": (
        "SELECT project_id FROM experience_events "
        "WHERE tenant_id=? AND session_id=? AND project_id IS NOT NULL LIMIT 1"
    ),
}


class SourceError(ValueError):
    """来源校验失败；``code`` 供 API 映射为稳定错误码。"""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


def _text(value: Any) -> str:
    return str(value).strip() if value is not None else ""


def resolve_source(db, tenant_id: str, source_type: str, source_id: str) -> str | None:
    """确认来源存在并返回其项目 ID（无法解析出项目时返回 None）。"""
    if source_type not in domain.SOURCE_TYPES:
        raise SourceError("unsupported_source_type", "unsupported source type")
    query = _EXISTS[source_type]
    row = db.execute(query, (tenant_id, source_id)).fetchone()
    if row is None:
        raise SourceError(
            "source_not_found", "source does not exist or does not belong to this tenant"
        )
    project = db.execute(_PROJECT[source_type], (tenant_id, source_id)).fetchone()
    value = project["project_id"] if project is not None else None
    return str(value) if value else None


def insert_source(
    db,
    tenant_id: str,
    candidate_id: str,
    *,
    source_type: str,
    source_id: str,
    project_id: str | None = None,
    evidence_ref: str = "",
    contribution: str = "",
) -> bool:
    """低层幂等插入；重复关联返回 False。"""
    cursor = db.execute(
        "INSERT INTO skill_candidate_sources("
        "id,tenant_id,candidate_id,source_type,source_id,project_id,evidence_ref,contribution"
        ") VALUES(?,?,?,?,?,?,?,?) "
        "ON CONFLICT (tenant_id, candidate_id, source_type, source_id) DO NOTHING",
        (
            str(uuid.uuid4()), tenant_id, candidate_id, source_type, source_id,
            project_id, (evidence_ref or "")[:200], (contribution or "")[:200],
        ),
    )
    return bool(getattr(cursor, "rowcount", 0))


def add_source(
    db,
    tenant_id: str,
    candidate: dict,
    *,
    source_type: str,
    source_id: str,
    project_id: str | None = None,
    evidence_ref: str = "",
    contribution: str = "",
) -> tuple[dict, bool]:
    """校验并追加来源；返回 ``(view, created)``。

    ``candidate`` 必须是已确认属于当前租户的候选视图。
    """
    source_id = _text(source_id)
    source_type = _text(source_type)
    if not source_id or not source_type:
        raise SourceError("source_required", "source_type and source_id are required")
    resolved = resolve_source(db, tenant_id, source_type, source_id)
    expected = candidate.get("project_id")
    declared = _text(project_id) or None
    if declared and resolved and declared != resolved:
        raise SourceError("source_project_mismatch", "declared project does not match the source")
    if expected:
        if not resolved or str(resolved) != str(expected):
            raise SourceError(
                "source_project_mismatch",
                "project-scoped candidate only accepts sources from the same project",
            )
    created = insert_source(
        db, tenant_id, candidate["id"],
        source_type=source_type, source_id=source_id, project_id=resolved,
        evidence_ref=evidence_ref, contribution=contribution,
    )
    db.commit()
    view = source_view(db, tenant_id, candidate["id"], source_type, source_id)
    return view, created


def source_view(db, tenant_id: str, candidate_id: str, source_type: str, source_id: str) -> dict:
    row = db.execute(
        "SELECT * FROM skill_candidate_sources "
        "WHERE tenant_id=? AND candidate_id=? AND source_type=? AND source_id=?",
        (tenant_id, candidate_id, source_type, source_id),
    ).fetchone()
    return _view(row) if row else {}


def list_sources(db, tenant_id: str, candidate_id: str) -> list[dict]:
    rows = db.execute(
        "SELECT * FROM skill_candidate_sources WHERE tenant_id=? AND candidate_id=? "
        "ORDER BY created_at, id",
        (tenant_id, candidate_id),
    ).fetchall()
    return [_view(row) for row in rows]


def _view(row) -> dict:
    item = dict(row)
    for key in ("id", "tenant_id", "candidate_id", "source_id", "project_id"):
        item[key] = str(item[key]) if item.get(key) else None
    return item
