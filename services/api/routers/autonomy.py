"""Autonomy v1: recurring Agent tasks scoped to a tenant."""
from __future__ import annotations

import json
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, ConfigDict
from starlette.concurrency import run_in_threadpool

from services.agent_runtime.tool_policy import filter_tools, normalize_policy, validate_allowlist
from services.api.database import get_db, is_integrity_error
from services.api.routers.agent import AgentRunResult, create_agent_run, load_bound_tools
from services.api.routers.common import audit, is_admin, require_admin
from services.api.routers.models import (
    AgentRunRequest,
    AgentScheduleCreateRequest,
    AgentScheduleUpdateRequest,
)
from services.api.security import current_user

router = APIRouter()


class AgentScheduleView(BaseModel):
    """One schedule as built by ``_view(row)``."""

    model_config = ConfigDict(extra="allow")

    id: str
    name: str
    agent_id: str
    agent_name: str | None = None
    knowledge_base_id: str
    knowledge_base_name: str | None = None
    question: str
    interval_seconds: int
    enabled: bool
    allowed_tools: list[Any] = []
    max_risk_level: str
    next_run_at: Any = None
    last_run_at: Any = None
    last_run_id: str | None = None
    last_error: Any = None
    user_email: str | None = None
    created_at: Any = None
    updated_at: Any = None


class AgentScheduleRunView(BaseModel):
    """One trigger history row from ``list_schedule_runs``."""

    model_config = ConfigDict(extra="allow")

    id: str
    status: str
    agent_status: str | None = None
    created_at: Any = None
    started_at: Any = None
    completed_at: Any = None
    error: str = ""
    cost_usd: float = 0.0


def _view(row) -> dict:
    allowed_tools = row["allowed_tools"] or []
    if isinstance(allowed_tools, str):
        try:
            allowed_tools = json.loads(allowed_tools)
        except ValueError:
            allowed_tools = []
    return {
        "id": str(row["id"]),
        "name": row["name"],
        "agent_id": str(row["agent_id"]),
        "agent_name": row.get("agent_name"),
        "knowledge_base_id": str(row["knowledge_base_id"]),
        "knowledge_base_name": row.get("knowledge_base_name"),
        "question": row["question"],
        "interval_seconds": int(row["interval_seconds"]),
        "enabled": bool(row["enabled"]),
        "allowed_tools": allowed_tools,
        "max_risk_level": row["max_risk_level"],
        "next_run_at": row["next_run_at"],
        "last_run_at": row["last_run_at"],
        "last_run_id": str(row["last_run_id"]) if row["last_run_id"] else None,
        "last_error": row["last_error"],
        "user_email": row.get("user_email"),
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
    }


def _load(db, tenant_id: str, schedule_id: str):
    row = db.execute(
        "SELECT s.*,a.name AS agent_name,k.name AS knowledge_base_name,u.email AS user_email "
        "FROM agent_schedules s "
        "LEFT JOIN agent_definitions a ON a.id=s.agent_id AND a.tenant_id=s.tenant_id "
        "LEFT JOIN knowledge_bases k ON k.id=s.knowledge_base_id AND k.tenant_id=s.tenant_id "
        "LEFT JOIN users u ON u.id=s.user_id AND u.tenant_id=s.tenant_id "
        "WHERE s.id=? AND s.tenant_id=?",
        (schedule_id, tenant_id),
    ).fetchone()
    if not row:
        raise HTTPException(404, "Schedule not found")
    return row


def _validate_policy(db, tenant_id: str, agent_id: str, allowed_tools, max_risk_level: str) -> dict:
    try:
        policy = normalize_policy(allowed_tools, max_risk_level)
    except ValueError as error:
        raise HTTPException(422, str(error)) from error
    bound_tools = load_bound_tools(db, tenant_id, agent_id)
    try:
        validate_allowlist(policy["allowed_tools"], {tool["name"] for tool in bound_tools})
    except ValueError as error:
        raise HTTPException(422, str(error)) from error
    if not filter_tools(bound_tools, policy["allowed_tools"], policy["max_risk_level"]):
        raise HTTPException(422, "Agent has no enabled tool within the selected risk ceiling")
    return policy


def _validate_targets(db, tenant_id: str, agent_id: str, knowledge_base_id: str) -> None:
    agent = db.execute(
        "SELECT 1 FROM agent_definitions WHERE id=? AND tenant_id=? AND status='active'",
        (agent_id, tenant_id),
    ).fetchone()
    if not agent:
        raise HTTPException(422, "agent_id is not an active Agent of this tenant")
    knowledge_base = db.execute(
        "SELECT 1 FROM knowledge_bases WHERE id=? AND tenant_id=?",
        (knowledge_base_id, tenant_id),
    ).fetchone()
    if not knowledge_base:
        raise HTTPException(422, "knowledge_base_id is not a knowledge base of this tenant")


@router.get("/api/autonomy/schedules", response_model=list[AgentScheduleView], response_model_exclude_unset=True)
def list_schedules(auth=Depends(current_user), db=Depends(get_db)):
    require_admin(db, auth)
    rows = db.execute(
        "SELECT s.*,a.name AS agent_name,k.name AS knowledge_base_name,u.email AS user_email "
        "FROM agent_schedules s "
        "LEFT JOIN agent_definitions a ON a.id=s.agent_id AND a.tenant_id=s.tenant_id "
        "LEFT JOIN knowledge_bases k ON k.id=s.knowledge_base_id AND k.tenant_id=s.tenant_id "
        "LEFT JOIN users u ON u.id=s.user_id AND u.tenant_id=s.tenant_id "
        "WHERE s.tenant_id=? ORDER BY s.created_at DESC",
        (auth["tenant"],),
    ).fetchall()
    return [_view(row) for row in rows]


@router.post("/api/autonomy/schedules", status_code=201, response_model=AgentScheduleView, response_model_exclude_unset=True)
def create_schedule(body: AgentScheduleCreateRequest, auth=Depends(current_user), db=Depends(get_db)):
    require_admin(db, auth)
    _validate_targets(db, auth["tenant"], body.agent_id, body.knowledge_base_id)
    policy = _validate_policy(db, auth["tenant"], body.agent_id, body.allowed_tools, body.max_risk_level)
    schedule_id = str(uuid.uuid4())
    next_run_at = datetime.now(UTC) + timedelta(seconds=body.interval_seconds)
    try:
        db.execute(
            "INSERT INTO agent_schedules(id,tenant_id,user_id,agent_id,knowledge_base_id,name,"
            "question,interval_seconds,enabled,allowed_tools,max_risk_level,next_run_at,created_by) "
            "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (
                schedule_id, auth["tenant"], auth["sub"], body.agent_id, body.knowledge_base_id,
                body.name, body.question, body.interval_seconds, body.enabled,
                policy["allowed_tools"], policy["max_risk_level"], next_run_at, auth["sub"],
            ),
        )
        audit(db, auth, "autonomy.schedule.create", "agent_schedule", schedule_id, {
            "agent_id": body.agent_id, "interval_seconds": body.interval_seconds,
            "max_risk_level": policy["max_risk_level"],
        })
        db.commit()
    except Exception as error:
        db.rollback()
        if is_integrity_error(error):
            raise HTTPException(409, "Schedule name already exists in this tenant") from error
        raise
    return _view(_load(db, auth["tenant"], schedule_id))


@router.get("/api/autonomy/schedules/{schedule_id}", response_model=AgentScheduleView, response_model_exclude_unset=True)
def get_schedule(schedule_id: str, auth=Depends(current_user), db=Depends(get_db)):
    require_admin(db, auth)
    return _view(_load(db, auth["tenant"], schedule_id))


@router.patch("/api/autonomy/schedules/{schedule_id}", response_model=AgentScheduleView, response_model_exclude_unset=True)
def update_schedule(
    schedule_id: str,
    body: AgentScheduleUpdateRequest,
    auth=Depends(current_user),
    db=Depends(get_db),
):
    require_admin(db, auth)
    current = _load(db, auth["tenant"], schedule_id)
    fields = body.model_dump(exclude_unset=True)
    name = fields.get("name") or current["name"]
    agent_id = fields.get("agent_id") or str(current["agent_id"])
    knowledge_base_id = fields.get("knowledge_base_id") or str(current["knowledge_base_id"])
    question = fields.get("question") or current["question"]
    interval_seconds = int(fields.get("interval_seconds") or current["interval_seconds"])
    enabled = current["enabled"] if fields.get("enabled") is None else bool(fields["enabled"])
    _validate_targets(db, auth["tenant"], agent_id, knowledge_base_id)
    policy = _validate_policy(
        db, auth["tenant"], agent_id,
        fields.get("allowed_tools", current["allowed_tools"]),
        fields.get("max_risk_level") or current["max_risk_level"],
    )
    next_run_at = current["next_run_at"]
    if "interval_seconds" in fields or not enabled:
        next_run_at = datetime.now(UTC) + timedelta(seconds=interval_seconds)
    try:
        db.execute(
            "UPDATE agent_schedules SET name=?,agent_id=?,knowledge_base_id=?,question=?,"
            "interval_seconds=?,enabled=?,allowed_tools=?,max_risk_level=?,next_run_at=?,updated_at=now() "
            "WHERE id=? AND tenant_id=?",
            (
                name, agent_id, knowledge_base_id, question, interval_seconds, enabled,
                policy["allowed_tools"], policy["max_risk_level"], next_run_at,
                schedule_id, auth["tenant"],
            ),
        )
        audit(db, auth, "autonomy.schedule.update", "agent_schedule", schedule_id, {
            "fields": sorted(fields), "enabled": enabled, "max_risk_level": policy["max_risk_level"],
        })
        db.commit()
    except Exception as error:
        db.rollback()
        if is_integrity_error(error):
            raise HTTPException(409, "Schedule name already exists in this tenant") from error
        raise
    return _view(_load(db, auth["tenant"], schedule_id))


@router.delete("/api/autonomy/schedules/{schedule_id}", status_code=204)
def delete_schedule(schedule_id: str, auth=Depends(current_user), db=Depends(get_db)):
    require_admin(db, auth)
    _load(db, auth["tenant"], schedule_id)
    db.execute("DELETE FROM agent_schedules WHERE id=? AND tenant_id=?", (schedule_id, auth["tenant"]))
    audit(db, auth, "autonomy.schedule.delete", "agent_schedule", schedule_id, {})
    db.commit()


@router.get("/api/autonomy/schedules/{schedule_id}/runs", response_model=list[AgentScheduleRunView], response_model_exclude_unset=True)
def list_schedule_runs(
    schedule_id: str,
    limit: int = Query(default=50, ge=1, le=200),
    before: str | None = Query(default=None, max_length=64),
    auth=Depends(current_user),
    db=Depends(get_db),
):
    """每次触发都保留独立 Run；按计划查历史，用于排查漏跑与费用。"""
    schedule = _load(db, auth["tenant"], schedule_id)
    if not is_admin(db, auth) and str(schedule["user_id"]) != str(auth["sub"]):
        raise HTTPException(403, "Schedule is not visible to this user")
    clauses = ["er.tenant_id=?", "er.schedule_id=?"]
    values: list[object] = [auth["tenant"], schedule_id]
    if before:
        try:
            values.append(datetime.fromisoformat(before.replace("Z", "+00:00")))
        except ValueError as error:
            raise HTTPException(422, "before must be an ISO timestamp") from error
        clauses.append("er.created_at < ?")
    values.append(limit)
    rows = db.execute(
        "SELECT er.id,er.status,er.created_at,er.started_at,er.completed_at,er.total_cost_usd,"
        "ar.error,ar.status AS agent_status "
        "FROM execution_runs er LEFT JOIN agent_runs ar "
        "ON ar.id=er.id AND ar.tenant_id=er.tenant_id "
        "WHERE " + " AND ".join(clauses) + " ORDER BY er.created_at DESC LIMIT ?",
        tuple(values),
    ).fetchall()
    return [
        {
            "id": str(row["id"]),
            "status": row["status"],
            "agent_status": row["agent_status"],
            "created_at": row["created_at"],
            "started_at": row["started_at"],
            "completed_at": row["completed_at"],
            "error": row["error"] or "",
            "cost_usd": float(row["total_cost_usd"] or 0),
        }
        for row in rows
    ]


@router.post("/api/autonomy/schedules/{schedule_id}/run", response_model=AgentRunResult, response_model_exclude_unset=True)
async def run_schedule_now(schedule_id: str, auth=Depends(current_user), db=Depends(get_db)):
    """Run once through the normal Agent run path; does not change the cadence."""
    def prepare() -> tuple:
        """鉴权并读取计划；整段同步 DB 只做一次线程切换。"""
        require_admin(db, auth)
        schedule = _load(db, auth["tenant"], schedule_id)
        allowed_tools = schedule["allowed_tools"] or []
        if isinstance(allowed_tools, str):
            allowed_tools = json.loads(allowed_tools)
        return schedule, allowed_tools

    schedule, allowed_tools = await run_in_threadpool(prepare)
    result = await create_agent_run(
        AgentRunRequest(
            knowledge_base_id=str(schedule["knowledge_base_id"]),
            agent_id=str(schedule["agent_id"]),
            question=schedule["question"],
            allowed_tools=allowed_tools,
            max_risk_level=schedule["max_risk_level"],
            schedule_id=schedule_id,
        ),
        auth,
        db,
    )
    run_id = result.get("run_id")

    def finalize() -> None:
        db.execute(
            "UPDATE agent_schedules SET last_run_id=?,last_run_at=now(),last_error='',updated_at=now() "
            "WHERE id=? AND tenant_id=?",
            (run_id, schedule_id, auth["tenant"]),
        )
        audit(db, auth, "autonomy.schedule.run", "agent_schedule", schedule_id, {"run_id": run_id})
        db.commit()

    await run_in_threadpool(finalize)
    return result
