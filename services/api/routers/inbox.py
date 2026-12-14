"""「需要你」收件箱：待审批、等待确认与近期失败。

Three sources are aggregated instead of adding another table:

* ``approval`` — a pending ``tool_approvals`` row;
* ``question`` — an execution run paused on ``waiting_approval`` without a
  pending approval, i.e. the run needs a person to continue;
* ``failure``  — an execution run that failed in the last seven days.

The endpoint is read-only. Decisions still go through
``POST /api/tool-approvals/{id}/decision`` so the role and snapshot checks are
never bypassed.
"""
from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Literal

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, ConfigDict

from services.api.database import get_db
from services.api.routers.common import is_admin
from services.api.security import current_user

router = APIRouter()


class InboxCounts(BaseModel):
    model_config = ConfigDict(extra="allow")

    approval: int = 0
    question: int = 0
    failure: int = 0
    total: int = 0


class InboxItem(BaseModel):
    """One approval / paused question / recent failure row."""

    model_config = ConfigDict(extra="allow")

    id: str
    kind: str
    title: str
    subtitle: str
    status: str
    severity: str
    run_id: str | None = None
    approval_id: str | None = None
    requested_by: str | None = None
    created_at: str | None = None


class InboxResponse(BaseModel):
    model_config = ConfigDict(extra="allow")

    generated_at: str
    counts: InboxCounts
    items: list[InboxItem]


InboxKind = Literal["approval", "question", "failure"]
KIND_ORDER = {"approval": 0, "question": 1, "failure": 2}
FAILURE_WINDOW_DAYS = 7


def _iso(value) -> str | None:
    if isinstance(value, datetime):
        return value.astimezone(UTC).isoformat()
    return value


def _item(
    *,
    kind: str,
    item_id: str,
    title: str,
    subtitle: str,
    status: str,
    severity: str,
    created_at,
    run_id: str | None = None,
    approval_id: str | None = None,
    requested_by: str | None = None,
) -> dict:
    return {
        "id": f"{kind}:{item_id}",
        "kind": kind,
        "title": title,
        "subtitle": subtitle,
        "status": status,
        "severity": severity,
        "run_id": run_id,
        "approval_id": approval_id,
        "requested_by": requested_by,
        "created_at": _iso(created_at),
    }


def _approval_items(db, auth, admin: bool) -> list[dict]:
    clauses = ["a.tenant_id=?", "a.status='pending'"]
    values: list[object] = [auth["tenant"]]
    if not admin:
        clauses.append("(a.approver_user_id=? OR a.requested_by=?)")
        values.extend([auth["sub"], auth["sub"]])
    rows = db.execute(
        "SELECT a.id,a.created_at,a.requested_by,e.tool_name,e.run_id,t.risk_level "
        "FROM tool_approvals a "
        "JOIN tool_executions e ON e.id=a.execution_id AND e.tenant_id=a.tenant_id "
        "LEFT JOIN tool_definitions t ON t.id=e.tool_id AND t.tenant_id=e.tenant_id "
        "WHERE " + " AND ".join(clauses) + " ORDER BY a.created_at DESC LIMIT 100",
        tuple(values),
    ).fetchall()
    items = []
    for row in rows:
        risk = str(row["risk_level"] or "").upper()
        severity = "critical" if risk == "CRITICAL" else "high" if risk in {"HIGH", "CRITICAL"} else "medium"
        items.append(_item(
            kind="approval",
            item_id=str(row["id"]),
            title="工具执行等待审批",
            subtitle=f"{row['tool_name']} · {risk or '未分级'}",
            status="pending",
            severity=severity,
            created_at=row["created_at"],
            run_id=str(row["run_id"]) if row["run_id"] else None,
            approval_id=str(row["id"]),
            requested_by=str(row["requested_by"]) if row["requested_by"] else None,
        ))
    return items


def _question_items(db, auth, admin: bool) -> list[dict]:
    """Agent 主动提问（真实问题）优先，并保留旧的“暂停但无审批”兜底。"""
    clauses = ["q.tenant_id=?", "q.status='pending'", "ar.status='waiting_input'"]
    values: list[object] = [auth["tenant"]]
    if not admin:
        clauses.append("ar.user_id=?")
        values.append(auth["sub"])
    question_rows = db.execute(
        "SELECT q.id,q.run_id,q.created_at,q.question,q.step_id "
        "FROM agent_run_questions q "
        "JOIN agent_runs ar ON ar.id=q.run_id AND ar.tenant_id=q.tenant_id "
        "WHERE " + " AND ".join(clauses) + " ORDER BY q.created_at DESC LIMIT 100",
        tuple(values),
    ).fetchall()
    items = [
        _item(
            kind="question",
            item_id=str(row["id"]),
            title=str(row["question"] or "Agent 提问")[:80],
            subtitle="Agent 提问 · 等待你的回答",
            status="pending",
            severity="high",
            created_at=row["created_at"],
            run_id=str(row["run_id"]),
        )
        for row in question_rows
    ]

    clauses = ["er.tenant_id=?", "er.status='waiting_approval'"]
    values = [auth["tenant"]]
    if not admin:
        clauses.append("er.created_by=?")
        values.append(auth["sub"])
    rows = db.execute(
        "SELECT er.id,er.created_at,er.kind,er.permission_mode,ar.question "
        "FROM execution_runs er "
        "LEFT JOIN agent_runs ar ON ar.id=er.id AND ar.tenant_id=er.tenant_id "
        "WHERE " + " AND ".join(clauses) + " "
        "AND NOT EXISTS ("
        "  SELECT 1 FROM tool_executions e "
        "  JOIN tool_approvals a ON a.execution_id=e.id AND a.tenant_id=e.tenant_id "
        "  WHERE e.run_id=er.id AND e.tenant_id=er.tenant_id AND a.status='pending'"
        ") ORDER BY er.created_at DESC LIMIT 100",
        tuple(values),
    ).fetchall()
    for row in rows:
        question = str(row["question"] or "").strip()
        title = question[:80] if question else "运行等待你的确认"
        items.append(_item(
            kind="question",
            item_id=str(row["id"]),
            title=title,
            subtitle=f"{row['kind']} · {row['permission_mode'] or 'default'} · 运行已暂停",
            status="waiting_approval",
            severity="high",
            created_at=row["created_at"],
            run_id=str(row["id"]),
        ))
    return items


def _failure_items(db, auth, admin: bool) -> list[dict]:
    clauses = ["er.tenant_id=?", "er.status='failed'", "er.created_at >= ?"]
    values: list[object] = [auth["tenant"], datetime.now(UTC) - timedelta(days=FAILURE_WINDOW_DAYS)]
    if not admin:
        clauses.append("er.created_by=?")
        values.append(auth["sub"])
    rows = db.execute(
        "SELECT er.id,er.created_at,er.kind,ar.question,ar.error "
        "FROM execution_runs er "
        "LEFT JOIN agent_runs ar ON ar.id=er.id AND ar.tenant_id=er.tenant_id "
        "WHERE " + " AND ".join(clauses) + " ORDER BY er.created_at DESC LIMIT 100",
        tuple(values),
    ).fetchall()
    items = []
    for row in rows:
        question = str(row["question"] or "").strip()
        error = str(row["error"] or "").strip()
        items.append(_item(
            kind="failure",
            item_id=str(row["id"]),
            title=(question or "运行失败")[:80],
            subtitle=(error or f"{row['kind']} 运行失败")[:120],
            status="failed",
            severity="high",
            created_at=row["created_at"],
            run_id=str(row["id"]),
        ))
    return items


@router.get("/api/inbox", response_model=InboxResponse, response_model_exclude_unset=True)
def list_inbox(
    kinds: str = Query(default="approval,question,failure", max_length=64),
    limit: int = Query(default=50, ge=1, le=200),
    auth=Depends(current_user),
    db=Depends(get_db),
):
    requested = {
        value.strip() for value in kinds.split(",") if value.strip()
    } & {"approval", "question", "failure"}
    admin = is_admin(db, auth)

    buckets = {
        "approval": _approval_items(db, auth, admin),
        "question": _question_items(db, auth, admin),
        "failure": _failure_items(db, auth, admin),
    }
    counts = {kind: len(items) for kind, items in buckets.items()}
    counts["total"] = sum(counts.values())

    items = [item for kind in buckets if kind in requested for item in buckets[kind]]
    items.sort(key=lambda item: (KIND_ORDER[item["kind"]], -(datetime.fromisoformat(item["created_at"]).timestamp()
                                                                if item["created_at"] else 0)))
    return {
        "generated_at": datetime.now(UTC).isoformat(),
        "counts": counts,
        "items": items[:limit],
    }
