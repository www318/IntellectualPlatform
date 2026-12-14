"""每日情报：聚合当天执行、用量、新知识与决策。

数据来自既有表（agent_runs / workflow_runs / model_usage / documents / audit_logs），
不做任何回填或额外存储；按天窗口聚合，供「组织每日记录」视图使用。
"""
from __future__ import annotations

import datetime as _dt

from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict

from services.api.database import get_db
from services.api.routers.common import require_admin
from services.api.security import current_user

router = APIRouter()


class IntelligenceStatusGroup(BaseModel):
    model_config = ConfigDict(extra="allow")

    total: int
    by_status: dict[str, int]


class IntelligenceTokens(BaseModel):
    model_config = ConfigDict(extra="allow")

    prompt: int
    completion: int
    cost_usd: float


class IntelligenceKnowledge(BaseModel):
    model_config = ConfigDict(extra="allow")

    new_documents: int


class IntelligenceTopAgent(BaseModel):
    model_config = ConfigDict(extra="allow")

    name: str
    runs: int


class IntelligenceDecision(BaseModel):
    model_config = ConfigDict(extra="allow")

    action: str
    resource_type: str | None = None
    resource_id: str | None = None
    created_at: Any = None


class DailyIntelligence(BaseModel):
    model_config = ConfigDict(extra="allow")

    date: str
    agents: IntelligenceStatusGroup
    workflows: IntelligenceStatusGroup
    tokens: IntelligenceTokens
    knowledge: IntelligenceKnowledge
    top_agents: list[IntelligenceTopAgent]
    decisions: list[IntelligenceDecision]


def _window(date_str: str | None) -> tuple[str, str]:
    if date_str:
        try:
            day = _dt.date.fromisoformat(date_str)
        except ValueError as error:
            raise HTTPException(400, "date must be YYYY-MM-DD") from error
    else:
        day = _dt.date.today()
    start = _dt.datetime.combine(day, _dt.time.min)
    end = start + _dt.timedelta(days=1)
    return start.isoformat(), end.isoformat()


def _status_counts(rows) -> dict[str, int]:
    counts: dict[str, int] = {}
    for row in rows:
        counts[row["status"] or "unknown"] = int(row["n"])
    return counts


@router.get("/api/intelligence/daily", response_model=DailyIntelligence, response_model_exclude_unset=True)
def daily_intelligence(date: str | None = None, auth=Depends(current_user), db=Depends(get_db)):
    require_admin(db, auth)
    tenant = auth["tenant"]
    start, end = _window(date)

    agents_by_status = _status_counts(db.execute(
        "SELECT COALESCE(status,'unknown') AS status, COUNT(*) AS n FROM agent_runs "
        "WHERE tenant_id=? AND created_at>=? AND created_at<? GROUP BY status",
        (tenant, start, end),
    ).fetchall())

    workflows_by_status = _status_counts(db.execute(
        "SELECT COALESCE(status,'unknown') AS status, COUNT(*) AS n FROM workflow_runs "
        "WHERE tenant_id=? AND created_at>=? AND created_at<? GROUP BY status",
        (tenant, start, end),
    ).fetchall())

    usage = db.execute(
        "SELECT COALESCE(SUM(prompt_tokens),0) AS prompt, COALESCE(SUM(completion_tokens),0) AS completion, "
        "COALESCE(SUM(cost_usd),0) AS cost_usd FROM model_usage "
        "WHERE tenant_id=? AND created_at>=? AND created_at<?",
        (tenant, start, end),
    ).fetchone()

    new_documents = db.execute(
        "SELECT COUNT(*) AS n FROM documents WHERE tenant_id=? AND created_at>=? AND created_at<?",
        (tenant, start, end),
    ).fetchone()["n"]

    top_agents = db.execute(
        "SELECT d.name, COUNT(*) AS runs FROM agent_runs r "
        "JOIN agent_definitions d ON d.id=r.agent_id AND d.tenant_id=r.tenant_id "
        "WHERE r.tenant_id=? AND r.created_at>=? AND r.created_at<? "
        "GROUP BY d.name ORDER BY runs DESC LIMIT 10",
        (tenant, start, end),
    ).fetchall()

    decisions = db.execute(
        "SELECT action, resource_type, resource_id, created_at FROM audit_logs "
        "WHERE tenant_id=? AND created_at>=? AND created_at<? "
        "AND (resource_type='decision' OR action ILIKE '%decision%') "
        "ORDER BY created_at DESC LIMIT 20",
        (tenant, start, end),
    ).fetchall()

    return {
        "date": start[:10],
        "agents": {"total": sum(agents_by_status.values()), "by_status": agents_by_status},
        "workflows": {"total": sum(workflows_by_status.values()), "by_status": workflows_by_status},
        "tokens": {
            "prompt": int(usage["prompt"]),
            "completion": int(usage["completion"]),
            "cost_usd": round(float(usage["cost_usd"] or 0), 4),
        },
        "knowledge": {"new_documents": int(new_documents)},
        "top_agents": [{"name": row["name"], "runs": int(row["runs"])} for row in top_agents],
        "decisions": [dict(row) for row in decisions],
    }
