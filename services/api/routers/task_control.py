"""统一任务控制面：把现有执行索引包装成可查询、可控制的产品资源。

这里不新增任务表，也不复制 Agent 状态。``task_id`` 就是
``execution_runs.id``（与 ``agent_runs.id`` 相同），事件游标直接复用
``run_events.sequence``，因此桌面、手机与 CLI 看到的是同一条运行记录。

能力原则：运行时做不到的动作必须明确拒绝。当前 Harness 没有暂停能力，
``pause`` 一律返回 409；``resume`` 只对等待审批的 Agent Run 生效；``input``
只回答等待中的追问。其他 kind 只提供只读视图，由各自的 API 管理。
"""
from __future__ import annotations

import asyncio
import json
import time
from datetime import UTC, datetime
from typing import Any

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Query
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict
from starlette.concurrency import run_in_threadpool

from services.agent_runtime.harness import HarnessUnavailable, resolve_harness
from services.api.database import get_db
from services.api.execution_events import append_run_event, execution_status
from services.api.routers import agent as agent_routes
from services.api.routers import runs
from services.api.routers.common import audit, is_admin, owned_kb
from services.api.routers.models import (
    AgentQuestionAnswerRequest,
    AgentRunRequest,
    TaskInputRequest,
    TaskPreviewRequest,
    TaskWaitRequest,
)
from services.api.security import current_user

router = APIRouter()

CONTROL_KINDS = {"agent", "workflow", "team", "collaboration", "autonomy"}
TERMINAL = {"succeeded", "failed", "cancelled"}
AGENT_TERMINAL = {"completed", "failed", "cancelled", "dispatch_failed", "budget_exceeded", "partial"}
POLL_SECONDS = 0.5
PREVIEW_ANSWER_CHARS = 240


# --- response models -------------------------------------------------------
# See services/api/routers/runs.py for the convention: ``extra="allow"`` plus
# ``response_model_exclude_unset=True`` keeps the wire format unchanged while
# publishing a named schema. Timestamps stay ``Any``; ``_task_view`` builds a
# dict whose optional keys depend on ``detail``, so those fields default to
# None and are omitted again by exclude_unset when absent.


class TaskCapability(BaseModel):
    model_config = ConfigDict(extra="allow")

    supported: bool
    states: list[str] = []
    reason: str | None = None


class TaskActions(BaseModel):
    model_config = ConfigDict(extra="allow")

    pause: TaskCapability
    resume: TaskCapability
    cancel: TaskCapability
    input: TaskCapability
    wait: TaskCapability


class TaskUsage(BaseModel):
    model_config = ConfigDict(extra="allow")

    prompt_tokens: int
    completion_tokens: int
    cost_usd: float


class AgentTaskInfo(BaseModel):
    model_config = ConfigDict(extra="allow")

    id: str
    agent_id: str | None = None
    agent_name: str = ""
    question: str = ""
    answer: str = ""
    error: str = ""
    status: str = ""
    public_status: Any = None
    schedule_id: str | None = None


class PendingTaskQuestion(BaseModel):
    model_config = ConfigDict(extra="allow")

    id: str
    step_id: str | None = None
    question: str
    options: list[Any] = []
    created_at: Any = None


class TaskChild(BaseModel):
    model_config = ConfigDict(extra="allow")

    id: str
    kind: str
    status: str
    created_at: Any = None


class TaskArtifact(BaseModel):
    model_config = ConfigDict(extra="allow")

    id: str
    name: str
    version: int = 1
    media_type: str | None = None


class TaskView(BaseModel):
    model_config = ConfigDict(extra="allow")

    id: str
    kind: str
    status: str
    project_id: str | None = None
    parent_run_id: str | None = None
    trace_id: str = ""
    created_by: str | None = None
    created_at: Any = None
    started_at: Any = None
    completed_at: Any = None
    next_sequence: int = 0
    permission_mode: str = "default"
    usage: TaskUsage
    actions: TaskActions
    # list (non-detail) agent summary fields
    answer_preview: str | None = None
    question_preview: str | None = None
    agent_status: str | None = None
    schedule_id: str | None = None
    # detail fields
    agent: AgentTaskInfo | None = None
    pending_question: PendingTaskQuestion | None = None
    pending_approval_id: str | None = None
    children: list[TaskChild] | None = None
    artifacts: list[TaskArtifact] | None = None


class TaskEventsPage(BaseModel):
    model_config = ConfigDict(extra="allow")

    task_id: str
    status: str
    events: list[runs.RunEventEnvelope]
    next_after: int | None = None
    terminal: bool
    sse_url: str


class TaskCancelResult(BaseModel):
    model_config = ConfigDict(extra="allow")

    task_id: str
    status: str
    unchanged: bool


class TaskInputResult(BaseModel):
    model_config = ConfigDict(extra="allow")

    task_id: str
    question_id: str
    status: str


class TaskWaitResult(BaseModel):
    model_config = ConfigDict(extra="allow")

    task: TaskView
    terminal: bool
    timed_out: bool


class TaskPreviewAgent(BaseModel):
    model_config = ConfigDict(extra="allow")

    id: str
    name: str


class TaskPreviewHarness(BaseModel):
    model_config = ConfigDict(extra="allow")

    id: str | None = None
    name: str
    kind: str
    protocol: str = ""


class TaskPreviewWorkspace(BaseModel):
    model_config = ConfigDict(extra="allow")

    id: str | None = None
    path: str | None = None
    will_create: bool


class TaskPreviewTool(BaseModel):
    model_config = ConfigDict(extra="allow")

    name: str
    risk_level: str | None = None
    requires_approval: bool


class TaskPreviewBudget(BaseModel):
    model_config = ConfigDict(extra="allow")

    run_limit_usd: float | None = None
    month_spend_usd: float = 0
    month_limit_usd: float | None = None


class TaskPreview(BaseModel):
    model_config = ConfigDict(extra="allow")

    kind: str
    question: str
    agent: TaskPreviewAgent
    harness: TaskPreviewHarness
    permission_mode: str = "default"
    project_id: str | None = None
    workspace: TaskPreviewWorkspace
    tools: list[TaskPreviewTool] = []
    budget: TaskPreviewBudget
    estimated_steps: int | None = None
    warnings: list[str] = []
    actions: TaskActions


def _iso(value: Any) -> Any:
    if isinstance(value, datetime):
        return value.astimezone(UTC).isoformat()
    return value


def _preview(text: Any, limit: int = PREVIEW_ANSWER_CHARS) -> str:
    value = str(text or "")
    return value if len(value) <= limit else value[: limit - 1] + "…"


def _capability(supported: bool, *, states: list[str] | None = None,
                reason: str = "") -> dict[str, Any]:
    payload: dict[str, Any] = {"supported": supported}
    if states is not None:
        payload["states"] = states
    if reason:
        payload["reason"] = reason
    return payload


def _actions(kind: str, status: str) -> dict[str, Any]:
    """按真实能力返回动作矩阵，不把“暂不支持”伪装成可用。"""
    if kind != "agent":
        reason = "该任务类型由各自 API 管理，统一控制面只提供只读视图"
        return {
            "pause": _capability(False, reason=reason),
            "resume": _capability(False, reason=reason),
            "cancel": _capability(False, reason=reason),
            "input": _capability(False, reason=reason),
            "wait": _capability(True),
        }
    pause_reason = "当前 Harness 不支持运行中暂停，请取消或等待完成"
    return {
        "pause": _capability(False, reason=pause_reason),
        "resume": _capability(True, states=["waiting_approval"]),
        "cancel": _capability(True, states=["queued", "running", "waiting_approval", "waiting_input"]),
        "input": _capability(True, states=["waiting_input"]),
        "wait": _capability(True),
    }


def _unsupported(action: str, kind: str, reason: str, **extra: Any) -> HTTPException:
    detail = {
        "code": "unsupported_action",
        "action": action,
        "kind": kind,
        "reason": reason,
        "supported": False,
        **extra,
    }
    return HTTPException(409, detail=detail)


def _conflict(code: str, message: str, **extra: Any) -> HTTPException:
    return HTTPException(409, detail={"code": code, "reason": message, "supported": True, **extra})


def _base_view(row) -> dict[str, Any]:
    kind = str(row["kind"] or "agent")
    return {
        "id": str(row["id"]),
        "kind": kind,
        "status": str(row["status"] or ""),
        "project_id": str(row["project_id"]) if row["project_id"] else None,
        "parent_run_id": str(row["parent_run_id"]) if row["parent_run_id"] else None,
        "trace_id": row["trace_id"] or "",
        "created_by": str(row["created_by"]) if row["created_by"] else None,
        "created_at": _iso(row["created_at"]),
        "started_at": _iso(row["started_at"]),
        "completed_at": _iso(row["completed_at"]),
        "next_sequence": int(row["next_sequence"] or 0),
        "permission_mode": row.get("permission_mode") or "default",
        "usage": {
            "prompt_tokens": int(row["total_prompt_tokens"] or 0),
            "completion_tokens": int(row["total_completion_tokens"] or 0),
            "cost_usd": float(row["total_cost_usd"] or 0),
        },
        "actions": _actions(kind, str(row["status"] or "")),
    }


def _agent_detail(db, tenant_id: str, task_id: str) -> dict[str, Any] | None:
    row = db.execute(
        "SELECT r.id,r.agent_id,r.question,r.answer,r.error,r.status,r.permission_mode,"
        "r.schedule_id,a.name AS agent_name "
        "FROM agent_runs r LEFT JOIN agent_definitions a "
        "ON a.id=r.agent_id AND a.tenant_id=r.tenant_id "
        "WHERE r.id=? AND r.tenant_id=?",
        (task_id, tenant_id),
    ).fetchone()
    if not row:
        return None
    return {
        "id": str(row["id"]),
        "agent_id": str(row["agent_id"]) if row["agent_id"] else None,
        "agent_name": row["agent_name"] or "",
        "question": row["question"] or "",
        "answer": row["answer"] or "",
        "error": row["error"] or "",
        "status": str(row["status"] or ""),
        "public_status": execution_status(row["status"]),
        "schedule_id": str(row["schedule_id"]) if row["schedule_id"] else None,
    }


def _pending_question(db, tenant_id: str, task_id: str) -> dict[str, Any] | None:
    row = db.execute(
        "SELECT id,step_id,question,options_json,created_at FROM agent_run_questions "
        "WHERE tenant_id=? AND run_id=? AND status='pending' "
        "ORDER BY created_at DESC LIMIT 1",
        (tenant_id, task_id),
    ).fetchone()
    if not row:
        return None
    options = row["options_json"]
    if isinstance(options, str):
        try:
            options = json.loads(options or "[]")
        except ValueError:
            options = []
    return {
        "id": str(row["id"]),
        "step_id": row["step_id"],
        "question": row["question"],
        "options": options if isinstance(options, list) else [],
        "created_at": _iso(row["created_at"]),
    }


def _pending_approval(db, tenant_id: str, task_id: str) -> str | None:
    row = db.execute(
        "SELECT a.id FROM tool_approvals a JOIN tool_executions e ON e.id=a.execution_id "
        "WHERE e.run_id=? AND a.tenant_id=? AND a.status='pending' "
        "ORDER BY a.created_at DESC LIMIT 1",
        (task_id, tenant_id),
    ).fetchone()
    return str(row["id"]) if row else None


def _task_view(db, auth, row, *, detail: bool = False) -> dict[str, Any]:
    view = _base_view(row)
    tenant_id = auth["tenant"]
    if view["kind"] == "agent":
        info = _agent_detail(db, tenant_id, view["id"])
        if info:
            if detail:
                view["agent"] = info
            else:
                view["answer_preview"] = _preview(info["answer"])
                view["question_preview"] = _preview(info["question"], 160)
                view["agent_status"] = info["status"]
            view["schedule_id"] = info["schedule_id"]
    if not detail:
        return view

    view["agent"] = _agent_detail(db, tenant_id, view["id"])
    view["pending_question"] = _pending_question(db, tenant_id, view["id"])
    view["pending_approval_id"] = _pending_approval(db, tenant_id, view["id"])
    children = db.execute(
        "SELECT id,kind,status,created_at FROM execution_runs "
        "WHERE tenant_id=? AND parent_run_id=? ORDER BY created_at",
        (tenant_id, view["id"]),
    ).fetchall()
    view["children"] = [
        {
            "id": str(child["id"]),
            "kind": child["kind"],
            "status": child["status"],
            "created_at": _iso(child["created_at"]),
        }
        for child in children
    ]
    artifacts = db.execute(
        "SELECT id,name,version,media_type FROM artifacts "
        "WHERE tenant_id=? AND run_id=? AND status='ready' ORDER BY version DESC LIMIT 20",
        (tenant_id, view["id"]),
    ).fetchall()
    view["artifacts"] = [
        {
            "id": str(item["id"]),
            "name": item["name"],
            "version": int(item["version"] or 1),
            "media_type": item["media_type"],
        }
        for item in artifacts
    ]
    return view


def _agent_row(db, tenant_id: str, task_id: str):
    return db.execute(
        "SELECT id,user_id,agent_id,knowledge_base_id,status,question,answer,error,"
        "permission_mode,schedule_id FROM agent_runs WHERE id=? AND tenant_id=?",
        (task_id, tenant_id),
    ).fetchone()


def _require_agent(db, tenant_id: str, task_id: str, row):
    """非 Agent kind 的动作一律明确拒绝。"""
    if str(row["kind"]) != "agent":
        raise _unsupported(
            "control", str(row["kind"]),
            "该任务类型由各自 API 管理，统一控制面只提供只读视图",
        )
    detail = _agent_row(db, tenant_id, task_id)
    if not detail:
        raise HTTPException(404, "Agent run not found")
    return detail


@router.post("/api/task-control/preview", response_model=TaskPreview, response_model_exclude_unset=True)
def preview_task(body: TaskPreviewRequest, auth=Depends(current_user), db=Depends(get_db)):
    """展示即将运行的 Agent、Harness、权限、工作区与预算；不创建任何记录。"""
    if body.kind not in CONTROL_KINDS:
        raise HTTPException(422, "Unknown task kind")
    if body.kind != "agent":
        raise _unsupported("preview", body.kind, "当前只支持预览 Agent 任务")

    if body.agent_id:
        agent_row = db.execute(
            "SELECT id,name FROM agent_definitions WHERE id=? AND tenant_id=? AND status='active'",
            (body.agent_id, auth["tenant"]),
        ).fetchone()
    else:
        agent_row = db.execute(
            "SELECT id,name FROM agent_definitions "
            "WHERE tenant_id=? AND name='Knowledge Assistant' AND status='active'",
            (auth["tenant"],),
        ).fetchone()
    if not agent_row:
        raise HTTPException(404, "Agent not found")
    agent_id = str(agent_row["id"])

    if body.knowledge_base_id:
        owned_kb(db, auth["tenant"], body.knowledge_base_id)

    try:
        harness = resolve_harness(db, auth["tenant"], agent_id)
    except HarnessUnavailable as error:
        raise HTTPException(400, str(error)) from None

    workspace = db.execute(
        "SELECT id FROM agent_workspaces "
        "WHERE tenant_id=? AND owner_user_id=? AND agent_id=? AND status='active' "
        "ORDER BY last_activity_at DESC LIMIT 1",
        (auth["tenant"], auth["sub"], agent_id),
    ).fetchone()
    warnings: list[str] = []
    if workspace is None:
        warnings.append("运行时会创建 Agent 工作区")

    tools = db.execute(
        "SELECT t.name,t.risk_level,COALESCE(b.requires_approval,FALSE) AS requires_approval "
        "FROM agent_tool_bindings b JOIN tool_definitions t "
        "ON t.id=b.tool_id AND t.tenant_id=b.tenant_id "
        "WHERE b.tenant_id=? AND b.agent_id=? AND b.enabled=TRUE "
        "ORDER BY t.name",
        (auth["tenant"], agent_id),
    ).fetchall()

    month = db.execute(
        "SELECT COALESCE(SUM(cost_usd),0) AS spend FROM model_usage "
        "WHERE tenant_id=? AND created_at >= date_trunc('month', now())",
        (auth["tenant"],),
    ).fetchone()
    import os

    run_limit = os.getenv("IPX_RUN_BUDGET_USD", "").strip()
    month_limit = os.getenv("IPX_MONTH_BUDGET_USD", "").strip()

    return {
        "kind": "agent",
        "question": body.question,
        "agent": {"id": agent_id, "name": agent_row["name"]},
        "harness": {
            "id": harness.harness_id,
            "name": harness.name,
            "kind": harness.kind,
            "protocol": str((harness.config or {}).get("protocol") or ""),
        },
        "permission_mode": body.permission_mode,
        "project_id": body.project_id,
        "workspace": {
            "id": str(workspace["id"]) if workspace else None,
            "path": None,
            "will_create": workspace is None,
        },
        "tools": [
            {
                "name": tool["name"],
                "risk_level": tool["risk_level"],
                "requires_approval": bool(tool["requires_approval"]),
            }
            for tool in tools
        ],
        "budget": {
            "run_limit_usd": float(run_limit) if run_limit else None,
            "month_spend_usd": float(month["spend"] or 0),
            "month_limit_usd": float(month_limit) if month_limit else None,
        },
        "estimated_steps": None,
        "warnings": warnings,
        "actions": _actions("agent", "queued"),
    }


@router.post("/api/task-control/tasks", status_code=201, response_model=agent_routes.AgentRunResult | TaskView, response_model_exclude_unset=True)
async def create_task(body: AgentRunRequest, auth=Depends(current_user), db=Depends(get_db)):
    """创建 Agent 任务；其他 kind 由各自现有入口创建。"""
    result = await agent_routes.create_agent_run(body, auth, db)
    run_id = str(result.get("run_id") or "")
    if not run_id:
        return result
    row = db.execute(
        "SELECT * FROM execution_runs WHERE id=? AND tenant_id=?",
        (run_id, auth["tenant"]),
    ).fetchone()
    if not row:
        return result
    return _task_view(db, auth, row, detail=True)


@router.get("/api/task-control/tasks", response_model=list[TaskView], response_model_exclude_unset=True)
def list_tasks(
    limit: int = Query(default=50, ge=1, le=200),
    kind: str | None = Query(default=None, max_length=24),
    status: str | None = Query(default=None, max_length=24),
    owner: str = Query(default="me", max_length=64),
    device_id: str | None = Query(default=None, max_length=64),
    schedule_id: str | None = Query(default=None, max_length=64),
    parent_id: str | None = Query(default=None, max_length=64),
    before: str | None = Query(default=None, max_length=64),
    auth=Depends(current_user),
    db=Depends(get_db),
):
    clauses = ["er.tenant_id=?"]
    values: list[Any] = [auth["tenant"]]
    admin = is_admin(db, auth)
    if owner == "all":
        if not admin:
            raise HTTPException(403, "Only an administrator can list every owner")
    elif owner == "me" or not owner:
        clauses.append("er.created_by=?")
        values.append(auth["sub"])
    else:
        if not admin and str(owner) != str(auth["sub"]):
            raise HTTPException(403, "Tasks are not visible to this user")
        clauses.append("er.created_by=?")
        values.append(owner)
    if kind:
        clauses.append("er.kind=?")
        values.append(kind)
    if status:
        clauses.append("er.status=?")
        values.append(status)
    if schedule_id:
        clauses.append("er.schedule_id=?")
        values.append(schedule_id)
    if parent_id:
        clauses.append("er.parent_run_id=?")
        values.append(parent_id)
    if device_id:
        clauses.append(
            "EXISTS (SELECT 1 FROM device_requests dr WHERE dr.tenant_id=er.tenant_id "
            "AND dr.run_id=er.id AND dr.device_id=?)"
        )
        values.append(device_id)
    if before:
        try:
            cursor = datetime.fromisoformat(before.replace("Z", "+00:00"))
        except ValueError as error:
            raise HTTPException(422, "before must be an ISO timestamp") from error
        clauses.append("er.created_at < ?")
        values.append(cursor)
    values.append(limit)
    rows = db.execute(
        "SELECT er.* FROM execution_runs er WHERE " + " AND ".join(clauses)
        + " ORDER BY er.created_at DESC LIMIT ?",
        tuple(values),
    ).fetchall()
    return [_task_view(db, auth, row) for row in rows]


@router.get("/api/task-control/tasks/{task_id}", response_model=TaskView, response_model_exclude_unset=True)
def get_task(task_id: str, auth=Depends(current_user), db=Depends(get_db)):
    row = runs._authorized_run(db, auth, task_id)
    return _task_view(db, auth, row, detail=True)


@router.get("/api/task-control/tasks/{task_id}/events", response_model=TaskEventsPage, response_model_exclude_unset=True)
def get_task_events(
    task_id: str,
    after: int = Query(default=0, ge=0),
    limit: int = Query(default=200, ge=1, le=500),
    auth=Depends(current_user),
    db=Depends(get_db),
):
    row = runs._authorized_run(db, auth, task_id)
    events, next_after = runs._events_page(db, task_id, after, limit)
    return {
        "task_id": task_id,
        "status": row["status"],
        "events": events,
        "next_after": next_after,
        "terminal": row["status"] in TERMINAL,
        "sse_url": f"/api/runs/{task_id}/events?after={next_after or after}",
    }


@router.post("/api/task-control/tasks/{task_id}/pause")
def pause_task(task_id: str, auth=Depends(current_user), db=Depends(get_db)):
    row = runs._authorized_run(db, auth, task_id)
    audit(db, auth, "task.pause.unsupported", "execution_run", task_id,
          {"kind": row["kind"], "status": row["status"]})
    db.commit()
    raise _unsupported(
        "pause", str(row["kind"]),
        "当前 Harness 不支持运行中暂停，请取消或等待完成",
    )


@router.post("/api/task-control/tasks/{task_id}/resume")
def resume_task(
    task_id: str,
    background_tasks: BackgroundTasks,
    auth=Depends(current_user),
    db=Depends(get_db),
):
    row = runs._authorized_run(db, auth, task_id)
    detail = _require_agent(db, auth["tenant"], task_id, row)
    status = str(detail["status"] or "")
    if status == "waiting_input":
        raise _conflict(
            "input_required", "运行正在等待回答，请使用 input 提交答案",
            pending_question=_pending_question(db, auth["tenant"], task_id),
        )
    if status in AGENT_TERMINAL:
        raise _conflict("not_resumable", f"运行已结束：{status}", status=execution_status(status))
    if status != "waiting_approval":
        if status == "running":
            return JSONResponse(status_code=200, content={
                "task_id": task_id, "status": "already_resuming",
                "accepted": True, "already_resuming": True,
            })
        raise _conflict("invalid_state", f"运行当前状态不可恢复：{status}", status=status)

    owner = agent_routes._new_resume_owner("task")
    claimed = db.execute(
        "UPDATE agent_runs SET status='running',answer='',error='',resume_owner=?,"
        "resume_lease_expires_at=?,lease_generation=lease_generation+1,"
        "updated_at=CURRENT_TIMESTAMP "
        "WHERE id=? AND tenant_id=? AND status='waiting_approval' "
        "RETURNING lease_generation",
        (
            owner,
            datetime.now(UTC) + agent_routes.RESUME_LEASE,
            task_id,
            auth["tenant"],
        ),
    ).fetchone()
    if not claimed:
        db.rollback()
        current = _agent_row(db, auth["tenant"], task_id)
        current_status = str(current["status"]) if current else ""
        if current_status == "running":
            return JSONResponse(status_code=200, content={
                "task_id": task_id, "status": "already_resuming",
                "accepted": True, "already_resuming": True,
            })
        if current_status == "waiting_input":
            raise _conflict("input_required", "运行正在等待回答，请使用 input 提交答案")
        if current_status in AGENT_TERMINAL:
            raise _conflict("not_resumable", f"运行已结束：{current_status}")
        raise _conflict("invalid_state", f"运行当前状态不可恢复：{current_status}")
    generation = int(claimed["lease_generation"])
    db.execute(
        "UPDATE execution_runs SET status='running',completed_at=NULL "
        "WHERE id=? AND tenant_id=?",
        (task_id, auth["tenant"]),
    )
    audit(db, auth, "task.resumed", "execution_run", task_id,
          {"lease_generation": generation})
    db.commit()
    append_run_event(
        auth["tenant"], task_id,
        {"type": "run", "run_id": task_id, "status": "running", "resumed_by": auth["sub"]},
        created_by=auth["sub"], permission_mode=str(row.get("permission_mode") or "default"),
    )
    background_tasks.add_task(
        agent_routes.resume_run_in_background,
        str(auth["tenant"]), str(detail["user_id"]), task_id, owner, generation,
    )
    return JSONResponse(status_code=202, content={
        "task_id": task_id, "status": "resuming",
        "accepted": True, "already_resuming": False,
    })


@router.post("/api/task-control/tasks/{task_id}/cancel", response_model=TaskCancelResult, response_model_exclude_unset=True)
def cancel_task(task_id: str, auth=Depends(current_user), db=Depends(get_db)):
    row = runs._authorized_run(db, auth, task_id)
    detail = _require_agent(db, auth["tenant"], task_id, row)
    status = str(detail["status"] or "")
    if status in AGENT_TERMINAL:
        return {
            "task_id": task_id,
            "status": execution_status(status),
            "unchanged": True,
        }
    result = agent_routes.cancel_agent_run(task_id, auth, db)
    return {
        "task_id": task_id,
        "status": result.get("status", "cancelled"),
        "unchanged": False,
    }


@router.post("/api/task-control/tasks/{task_id}/input", response_model=TaskInputResult, response_model_exclude_unset=True)
def input_task(
    task_id: str,
    body: TaskInputRequest,
    background_tasks: BackgroundTasks,
    auth=Depends(current_user),
    db=Depends(get_db),
):
    row = runs._authorized_run(db, auth, task_id)
    detail = _require_agent(db, auth["tenant"], task_id, row)
    answer = body.answer.strip()
    if not answer:
        if body.instruction.strip():
            raise _unsupported(
                "input", str(row["kind"]),
                "当前运行时不支持追加指令，只能在追问时提交答案",
            )
        raise HTTPException(422, "answer is required")
    if str(detail["status"] or "") != "waiting_input":
        raise _unsupported(
            "input", str(row["kind"]),
            "运行当前不在等待回答；追加指令尚未实现",
        )
    question = _pending_question(db, auth["tenant"], task_id)
    if not question:
        raise _conflict("input_required", "没有待回答的问题")
    result = agent_routes.answer_agent_question(
        question["id"],
        AgentQuestionAnswerRequest(answer=answer),
        background_tasks,
        auth,
        db,
    )
    return {
        "task_id": task_id,
        "question_id": question["id"],
        "status": result.get("status", "answered"),
    }


@router.post("/api/task-control/tasks/{task_id}/wait", response_model=TaskWaitResult, response_model_exclude_unset=True)
async def wait_task(
    task_id: str,
    body: TaskWaitRequest,
    auth=Depends(current_user),
    db=Depends(get_db),
):
    # 长轮询：每次醒来查一次库；查询放线程池，别让等待中的任务占住事件循环。
    row = await run_in_threadpool(runs._authorized_run, db, auth, task_id)
    deadline = time.monotonic() + body.timeout_seconds
    current = row
    while True:
        if str(current["status"]) in TERMINAL:
            return {
                "task": await run_in_threadpool(_task_view, db, auth, current, detail=True),
                "terminal": True,
                "timed_out": False,
            }
        if time.monotonic() >= deadline:
            return {
                "task": await run_in_threadpool(_task_view, db, auth, current, detail=True),
                "terminal": False,
                "timed_out": True,
            }
        await asyncio.sleep(POLL_SECONDS)

        def refresh():
            # 释放只读快照，避免长轮询把事务开到一个终态之后。
            db.rollback()
            return db.execute(
                "SELECT * FROM execution_runs WHERE id=? AND tenant_id=?",
                (task_id, auth["tenant"]),
            ).fetchone()

        current = await run_in_threadpool(refresh)
        if current is None:
            raise HTTPException(404, "Task not found")
