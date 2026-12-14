"""Unified execution runs and their durable event stream.

Both the Workspace task view and the Professional trace view read the same
``run_id``. Events are served from ``run_events``; the SSE response replays
from a sequence and then follows the run until it reaches a terminal status.
A dropped connection therefore loses nothing: reconnecting with
``Last-Event-ID`` (or ``?after=``) resumes exactly where it stopped.
"""
from __future__ import annotations

import asyncio
import json
from datetime import UTC, datetime
from typing import Any, AsyncIterator

from fastapi import APIRouter, Depends, Header, HTTPException, Query
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, ConfigDict
from starlette.concurrency import run_in_threadpool

from services.api.database import get_db
from services.api.routers.common import require_admin
from services.api.security import current_user

router = APIRouter()

TERMINAL = {"succeeded", "failed", "cancelled"}
HEARTBEAT_SECONDS = 15.0
POLL_SECONDS = 0.5


# --- response models -------------------------------------------------------
# Handlers used to return plain dicts, which FastAPI documents as an empty
# schema. Declaring the shape publishes it in the OpenAPI snapshot and the
# generated TypeScript client. Timestamps stay ``Any`` because they are
# datetimes or ISO strings depending on the view; ``extra="allow"`` plus
# ``response_model_exclude_unset`` keeps the wire format unchanged.


class PendingQuestion(BaseModel):
    model_config = ConfigDict(extra="allow")

    id: str
    step_id: str | None = None
    question: str
    options: list[Any] = []
    created_at: Any = None


class RunView(BaseModel):
    model_config = ConfigDict(extra="allow")

    id: str
    kind: str
    status: str
    permission_mode: str | None = None
    project_id: str | None = None
    parent_run_id: str | None = None
    trace_id: str | None = None
    created_by: str | None = None
    created_at: Any = None
    started_at: Any = None
    completed_at: Any = None
    next_sequence: int
    total_prompt_tokens: int
    total_completion_tokens: int
    total_cost_usd: float
    # Detail-only fields (GET /api/runs/{run_id}).
    question: str | None = None
    answer: str | None = None
    error: str | None = None
    agent_id: str | None = None
    knowledge_base_id: str | None = None
    conversation_id: str | None = None
    approval_count: int | None = None
    resume_count: int | None = None
    updated_at: Any = None
    model: str | None = None
    model_profile_name: str | None = None
    model_provider_name: str | None = None
    pending_question: PendingQuestion | None = None
    pending_approval_id: str | None = None
    citations: list[Any] | None = None


class RunEventEnvelope(BaseModel):
    model_config = ConfigDict(extra="allow")

    event_id: Any
    event_type: str
    tenant_id: str
    source: str
    aggregate_id: str
    aggregate_version: int
    occurred_at: Any
    payload: dict[str, Any]


class RunEventsPage(BaseModel):
    run_id: str
    status: str
    events: list[RunEventEnvelope]
    next_after: int | None = None
    terminal: bool


class RunTreeItem(BaseModel):
    model_config = ConfigDict(extra="allow")

    run_id: str
    parent_run_id: str | None = None
    root_run_id: str | None = None
    delegation_step_id: str | None = None
    child_sequence: int
    delegation_depth: int
    agent_id: str | None = None
    agent_name: str | None = None
    status: str
    sandbox_profile: str | None = None
    question: str | None = None
    answer: str | None = None
    error: str | None = None
    created_at: Any = None
    updated_at: Any = None
    children: list["RunTreeItem"] = []


class RunTree(BaseModel):
    root_run_id: str
    runs: list[RunTreeItem]
    count: int


class ChangeSetFile(BaseModel):
    model_config = ConfigDict(extra="allow")

    id: str
    path: str
    created: bool
    bytes: int
    backup: str
    undo_basis: str
    decision: str | None = None
    note: str
    decided_at: str | None = None


class ChangeSet(BaseModel):
    model_config = ConfigDict(extra="allow")

    id: str | None = None
    run_id: str
    status: str
    created_at: str | None = None
    decided_at: str | None = None
    files: list[ChangeSetFile]


class ChangeDecisionResult(BaseModel):
    status: str
    decision: str
    change_set: ChangeSet


class ChangeSetFileDecisionResult(BaseModel):
    status: str
    change_set: ChangeSet


def _is_admin(db, auth) -> bool:
    try:
        require_admin(db, auth)
        return True
    except HTTPException:
        return False


def _authorized_run(db, auth, run_id: str):
    row = db.execute(
        "SELECT * FROM execution_runs WHERE id=? AND tenant_id=?",
        (run_id, auth["tenant"]),
    ).fetchone()
    if not row:
        raise HTTPException(404, "Run not found")
    if str(row["created_by"] or "") != str(auth["sub"]) and not _is_admin(db, auth):
        raise HTTPException(403, "Run is not visible to this user")
    return row


def _run_view(row) -> dict:
    return {
        "id": row["id"],
        "kind": row["kind"],
        "status": row["status"],
        "permission_mode": row["permission_mode"],
        "project_id": row["project_id"],
        "parent_run_id": row["parent_run_id"],
        "trace_id": row["trace_id"],
        "created_by": row["created_by"],
        "created_at": row["created_at"],
        "started_at": row["started_at"],
        "completed_at": row["completed_at"],
        "next_sequence": int(row["next_sequence"] or 0),
        "total_prompt_tokens": int(row["total_prompt_tokens"] or 0),
        "total_completion_tokens": int(row["total_completion_tokens"] or 0),
        "total_cost_usd": float(row["total_cost_usd"] or 0),
    }


def _envelope(run_id: str, row) -> dict:
    occurred = row["created_at"]
    if isinstance(occurred, datetime):
        occurred = occurred.astimezone(UTC).isoformat()
    payload = row["payload"] if isinstance(row["payload"], dict) else json.loads(row["payload"] or "{}")
    return {
        "event_id": row["id"],
        "event_type": row["event_type"],
        "tenant_id": row["tenant_id"],
        "source": "ipx.execution",
        "aggregate_id": run_id,
        "aggregate_version": int(row["sequence"]),
        "occurred_at": occurred,
        "payload": payload,
    }


def _events_page(db, run_id: str, after: int, limit: int) -> tuple[list[dict], int | None]:
    rows = db.execute(
        "SELECT id,tenant_id,run_id,sequence,event_type,payload,created_at FROM run_events "
        "WHERE run_id=? AND sequence>? ORDER BY sequence LIMIT ?",
        (run_id, after, limit),
    ).fetchall()
    events = [_envelope(run_id, row) for row in rows]
    next_after = int(rows[-1]["sequence"]) if rows else None
    return events, next_after


def _sse_frame(event: dict) -> str:
    return (
        f"id: {event['aggregate_version']}\n"
        f"event: {event['event_type']}\n"
        f"data: {json.dumps(event, ensure_ascii=False, default=str)}\n\n"
    )


@router.get("/api/runs", response_model=list[RunView], response_model_exclude_unset=True)
def list_runs(
    limit: int = Query(default=50, ge=1, le=200),
    kind: str | None = Query(default=None, max_length=24),
    status: str | None = Query(default=None, max_length=24),
    auth=Depends(current_user),
    db=Depends(get_db),
):
    clauses = ["tenant_id=?"]
    values: list[object] = [auth["tenant"]]
    if not _is_admin(db, auth):
        clauses.append("created_by=?")
        values.append(auth["sub"])
    if kind:
        clauses.append("kind=?")
        values.append(kind)
    if status:
        clauses.append("status=?")
        values.append(status)
    values.append(limit)
    rows = db.execute(
        "SELECT * FROM execution_runs WHERE " + " AND ".join(clauses)
        + " ORDER BY created_at DESC LIMIT ?",
        tuple(values),
    ).fetchall()
    return [_run_view(row) for row in rows]


@router.get("/api/runs/{run_id}", response_model=RunView, response_model_exclude_unset=True)
def get_run(run_id: str, auth=Depends(current_user), db=Depends(get_db)):
    row = _authorized_run(db, auth, run_id)
    view = _run_view(row)
    detail = db.execute(
        "SELECT question,answer,error,agent_id,knowledge_base_id,conversation_id,"
        "permission_mode,approval_count,resume_count,created_at,updated_at "
        "FROM agent_runs WHERE id=? AND tenant_id=?",
        (run_id, auth["tenant"]),
    ).fetchone()
    if detail:
        for key in ("question", "answer", "error", "agent_id", "knowledge_base_id",
                    "conversation_id", "permission_mode", "approval_count", "resume_count"):
            view[key] = detail[key]
        view["updated_at"] = detail["updated_at"]
        # The run snapshot records the Profile actually selected for this run.
        # Resolve its public metadata so the details page can show the real
        # model identifier instead of making users infer it from a Profile name.
        run_row = db.execute(
            "SELECT definition_snapshot FROM agent_runs WHERE id=? AND tenant_id=?",
            (run_id, auth["tenant"]),
        ).fetchone()
        snapshot = run_row["definition_snapshot"] if run_row else None
        if isinstance(snapshot, str):
            try:
                snapshot = json.loads(snapshot)
            except (TypeError, ValueError):
                snapshot = {}
        snapshot = snapshot if isinstance(snapshot, dict) else {}
        profile_id = str(snapshot.get("run_model_profile_id") or "").strip()
        if snapshot.get("run_model"):
            view["model"] = snapshot["run_model"]
        if profile_id:
            profile = db.execute(
                "SELECT p.name AS profile_name,p.model,v.name AS provider_name "
                "FROM model_profiles p JOIN model_providers v "
                "ON v.id=p.provider_id AND v.tenant_id=p.tenant_id "
                "WHERE p.id=? AND p.tenant_id=?",
                (profile_id, auth["tenant"]),
            ).fetchone()
            if profile:
                view["model_profile_name"] = profile["profile_name"]
                view["model"] = profile["model"]
                view["model_provider_name"] = profile["provider_name"]
    question = db.execute(
        "SELECT id,step_id,question,options_json,created_at FROM agent_run_questions "
        "WHERE tenant_id=? AND run_id=? AND status='pending' ORDER BY created_at DESC LIMIT 1",
        (auth["tenant"], run_id),
    ).fetchone()
    if question:
        options = question["options_json"]
        view["pending_question"] = {
            "id": question["id"],
            "step_id": question["step_id"],
            "question": question["question"],
            "options": options if isinstance(options, list) else json.loads(options or "[]"),
            "created_at": question["created_at"],
        }
    else:
        view["pending_question"] = None
    # 一次运行可以多次进出审批门：详情里带上“当前”待批的那一张，前端据此在
    # 续跑再次暂停时就地渲染新的审批卡片。
    pending_approval = db.execute(
        "SELECT a.id FROM tool_approvals a JOIN tool_executions e ON e.id=a.execution_id "
        "WHERE e.run_id=? AND a.tenant_id=? AND a.status='pending' "
        "ORDER BY a.created_at DESC LIMIT 1",
        (run_id, auth["tenant"]),
    ).fetchone()
    view["pending_approval_id"] = str(pending_approval["id"]) if pending_approval else None
    # 引用随 Run 详情一起返回，供通用 Harness CLI 的 final 事件原样透传；
    # 旧客户端忽略这个新增字段即可。
    message = db.execute(
        "SELECT citations_json FROM agent_messages "
        "WHERE tenant_id=? AND run_id=? AND role='assistant' "
        "ORDER BY sequence_no DESC LIMIT 1",
        (auth["tenant"], run_id),
    ).fetchone()
    citations = message["citations_json"] if message else []
    if isinstance(citations, str):
        try:
            citations = json.loads(citations or "[]")
        except (TypeError, ValueError):
            citations = []
    view["citations"] = citations if isinstance(citations, list) else []
    return view


def _child_view(row) -> dict:
    """A child run as the Agent tree needs it: lineage first, answer second."""
    return {
        "run_id": row["id"],
        "parent_run_id": row["parent_run_id"],
        "root_run_id": row["root_run_id"],
        "delegation_step_id": row["delegation_step_id"],
        "child_sequence": int(row["child_sequence"] or 0),
        "delegation_depth": int(row["delegation_depth"] or 0),
        "agent_id": row["agent_id"],
        "agent_name": row["agent_name"],
        "status": row["status"],
        "sandbox_profile": row["sandbox_profile"],
        "question": row["question"],
        "answer": row["answer"],
        "error": row["error"],
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
        "children": [],
    }


@router.get("/api/runs/{run_id}/children", response_model=list[RunTreeItem], response_model_exclude_unset=True)
def list_run_children(
    run_id: str,
    limit: int = Query(default=100, ge=1, le=500),
    auth=Depends(current_user),
    db=Depends(get_db),
):
    """Direct children of one run, oldest first.

    The parent/child link is a first-class relationship now: this endpoint is
    what the Agent Command Center calls to expand a node, and what an operator
    uses to see which plan step produced which sub-run.
    """
    _authorized_run(db, auth, run_id)
    rows = db.execute(
        "SELECT r.id,r.parent_run_id,r.root_run_id,r.delegation_step_id,r.child_sequence,"
        "r.delegation_depth,r.agent_id,a.name AS agent_name,r.status,r.sandbox_profile,"
        "r.question,r.answer,r.error,r.created_at,r.updated_at "
        "FROM agent_runs r LEFT JOIN agent_definitions a "
        "ON a.id=r.agent_id AND a.tenant_id=r.tenant_id "
        "WHERE r.tenant_id=? AND r.parent_run_id=? "
        "ORDER BY r.child_sequence, r.created_at LIMIT ?",
        (auth["tenant"], run_id, limit),
    ).fetchall()
    return [_child_view(row) for row in rows]


@router.get("/api/runs/{run_id}/tree", response_model=RunTree, response_model_exclude_unset=True)
def get_run_tree(
    run_id: str,
    limit: int = Query(default=200, ge=1, le=1000),
    auth=Depends(current_user),
    db=Depends(get_db),
):
    """The whole task tree rooted at ``run_id``, as a flat list.

    A flat list (each item carrying ``parent_run_id``) beats a nested tree here:
    the canvas and the timeline both want to index runs by id and derive their
    own edges, and a nested payload would force the server to guess a layout.
    ``root_run_id`` makes the query one equality predicate even for a
    three-level chain.
    """
    _authorized_run(db, auth, run_id)
    rows = db.execute(
        "SELECT r.id,r.parent_run_id,r.root_run_id,r.delegation_step_id,r.child_sequence,"
        "r.delegation_depth,r.agent_id,a.name AS agent_name,r.status,r.sandbox_profile,"
        "r.question,r.answer,r.error,r.created_at,r.updated_at "
        "FROM agent_runs r LEFT JOIN agent_definitions a "
        "ON a.id=r.agent_id AND a.tenant_id=r.tenant_id "
        "WHERE r.tenant_id=? AND (r.id=? OR r.root_run_id=?) "
        "ORDER BY r.delegation_depth, r.child_sequence, r.created_at LIMIT ?",
        (auth["tenant"], run_id, run_id, limit),
    ).fetchall()
    runs = [_child_view(row) for row in rows]
    return {"root_run_id": run_id, "runs": runs, "count": len(runs)}


@router.get("/api/runs/{run_id}/events")
async def get_run_events(
    run_id: str,
    after: int = Query(default=0, ge=0),
    limit: int = Query(default=200, ge=1, le=500),
    format: str = Query(default="sse", pattern="^(sse|json)$"),
    last_event_id: str | None = Header(default=None, alias="Last-Event-ID"),
    auth=Depends(current_user),
    db=Depends(get_db),
):
    run = await run_in_threadpool(_authorized_run, db, auth, run_id)
    cursor = after
    if cursor == 0 and last_event_id:
        try:
            cursor = max(0, int(last_event_id))
        except ValueError:
            cursor = 0

    if format == "json":
        events, next_after = await run_in_threadpool(_events_page, db, run_id, cursor, limit)
        return {
            "run_id": run_id,
            "status": run["status"],
            "events": events,
            "next_after": next_after,
            "terminal": run["status"] in TERMINAL,
        }

    def events_since(current: int):
        return db.execute(
            "SELECT id,tenant_id,run_id,sequence,event_type,payload,created_at FROM run_events "
            "WHERE run_id=? AND sequence>? ORDER BY sequence LIMIT ?",
            (run_id, current, limit),
        ).fetchall()

    def run_status():
        return db.execute(
            "SELECT status FROM execution_runs WHERE id=? AND tenant_id=?",
            (run_id, auth["tenant"]),
        ).fetchone()

    async def stream() -> AsyncIterator[str]:
        yield "retry: 3000\n\n"
        last_beat = asyncio.get_running_loop().time()
        current = cursor
        while True:
            rows = await run_in_threadpool(events_since, current)
            for row in rows:
                event = _envelope(run_id, row)
                current = int(row["sequence"])
                yield _sse_frame(event)
            status = await run_in_threadpool(run_status)
            if status is None or status["status"] in TERMINAL:
                break
            now = asyncio.get_running_loop().time()
            if now - last_beat >= HEARTBEAT_SECONDS:
                yield ": keep-alive\n\n"
                last_beat = now
            await asyncio.sleep(POLL_SECONDS)

    return StreamingResponse(
        stream(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache, no-transform",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )


class ModelCallRequestView(BaseModel):
    model_config = ConfigDict(extra="allow")

    id: str
    authorization_id: str
    request_key: str
    purpose: str
    model: str = ""
    status: str
    reason: str = ""
    created_at: Any = None
    finished_at: Any = None


class ModelCallAuthorizationView(BaseModel):
    model_config = ConfigDict(extra="allow")

    id: str
    run_id: str
    conversation_id: str | None = None
    max_requests: int
    used_requests: int
    remaining_requests: int
    allowed_purposes: list[str] = []
    allow_fallback: bool = False
    status: str
    expires_at: Any = None
    created_at: Any = None
    updated_at: Any = None
    requests: list[ModelCallRequestView] = []


class RunModelUsageRow(BaseModel):
    model_config = ConfigDict(extra="allow")

    purpose: str
    model: str = ""
    records: int = 0
    prompt_tokens: int = 0
    completion_tokens: int = 0
    cached_input_tokens: int = 0
    reasoning_tokens: int = 0
    latency_ms: int = 0
    cost_usd: float | None = None
    unknown_cost: bool = False


class RunModelCallsView(BaseModel):
    model_config = ConfigDict(extra="allow")

    run_id: str
    authorizations: list[ModelCallAuthorizationView] = []
    usage: list[RunModelUsageRow] = []


class ChangeDecisionRequest(BaseModel):
    decision: str
    note: str = ""


@router.get("/api/runs/{run_id}/model-calls", response_model=RunModelCallsView, response_model_exclude_unset=True)
def get_run_model_calls(run_id: str, auth=Depends(current_user), db=Depends(get_db)):
    """This run's model-call authorization, ledger and per-purpose usage."""
    _authorized_run(db, auth, run_id)
    from services.model_gateway.call_control import run_model_call_summary

    return run_model_call_summary(db, auth["tenant"], run_id)


@router.get("/api/runs/{run_id}/changes", response_model=ChangeSet, response_model_exclude_unset=True)
def get_run_changes(run_id: str, auth=Depends(current_user), db=Depends(get_db)):
    """这一轮 Agent 写过的文件与人工审阅结论。"""
    _authorized_run(db, auth, run_id)
    from services.agent_runtime.changes import load_change_set

    return load_change_set(db, auth["tenant"], run_id)


@router.post(
    "/api/runs/{run_id}/changes/decision",
    response_model=ChangeDecisionResult,
    response_model_exclude_unset=True,
)
def decide_run_changes(
    run_id: str,
    body: ChangeDecisionRequest,
    auth=Depends(current_user),
    db=Depends(get_db),
):
    """本轮全部文件一次保留或一次撤销；撤销的内容还原由设备端完成。"""
    _authorized_run(db, auth, run_id)
    decision = body.decision.strip().lower()
    if decision not in {"accepted", "rejected"}:
        raise HTTPException(400, "decision must be accepted or rejected")
    from services.agent_runtime.changes import decide_all, load_change_set

    if not decide_all(db, auth["tenant"], run_id, auth["sub"], decision, body.note):
        raise HTTPException(404, "This run has no file changes to review")
    return {
        "status": "ok",
        "decision": decision,
        "change_set": load_change_set(db, auth["tenant"], run_id),
    }


@router.post(
    "/api/change-set-files/{file_id}/decision",
    response_model=ChangeSetFileDecisionResult,
    response_model_exclude_unset=True,
)
def decide_change_set_file(
    file_id: str,
    body: ChangeDecisionRequest,
    auth=Depends(current_user),
    db=Depends(get_db),
):
    """接受或拒绝单个文件；拒绝只记录结论，内容还原仍由设备端完成。"""
    decision = body.decision.strip().lower()
    if decision not in {"accepted", "rejected"}:
        raise HTTPException(400, "decision must be accepted or rejected")
    from services.agent_runtime.changes import change_set_file_run, decide_file, load_change_set

    run_id = change_set_file_run(db, auth["tenant"], file_id)
    if not run_id:
        raise HTTPException(404, "Change set file not found")
    _authorized_run(db, auth, run_id)
    decide_file(db, auth["tenant"], file_id, auth["sub"], decision, body.note)
    return {"status": "ok", "change_set": load_change_set(db, auth["tenant"], run_id)}
