"""Autonomy v3: explicit Agent-to-Agent delegation with sandboxed child runs.

A delegation creates a parent run (the orchestration record) and a restricted
child run that performs the actual work. The child inherits none of the parent
Agent's tool grants: its policy is capped at MEDIUM risk and excludes every
tool that needs a human approval, so delegation cannot be used to launder a
privileged action into a child.

Both runs are ordinary ``agent_runs`` rows, and the parent/child link is
recorded in ``agent_delegations`` so the Admin UI can audit what was asked,
which Agent answered, how long it took and whether the child was sandboxed.
"""
from __future__ import annotations

import asyncio
import json
import os
import time
import uuid

from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict
from starlette.concurrency import run_in_threadpool

from services.api.database import get_db
from services.api.routers.agent import execute_agent_run
from services.api.routers.common import audit, require_admin
from services.api.routers.models import AgentDelegateRequest, QueryRequest
from services.api.security import current_user

router = APIRouter()

#: The database constraint allows depth 0..4. The default stops at one hop
#: (orchestrator -> specialist) which covers the useful cases without opening
#: an unbounded chain of Agents.
MAX_DELEGATION_DEPTH = 4
DEFAULT_MAX_DELEGATION_DEPTH = 1
DEFAULT_TIMEOUT_SECONDS = 120.0


class DelegationResult(BaseModel):
    """Response of the REST delegation endpoint."""

    model_config = ConfigDict(extra="allow")

    delegation_id: str
    parent_run_id: str
    child_run_id: str
    parent_agent_id: str
    target_agent_id: str
    status: str
    child_status: str
    answer: str
    citations: list[Any] = []
    steps: list[Any] = []
    error: str
    approval_id: str | None = None
    duration_ms: int


class DelegationRecord(BaseModel):
    """One ``agent_delegations`` ledger row."""

    model_config = ConfigDict(extra="allow")

    id: Any
    parent_run_id: Any
    child_run_id: Any
    parent_agent_id: Any
    target_agent_id: Any
    knowledge_base_id: Any
    question: str
    status: str
    answer: str
    error: str
    duration_ms: int
    created_by: Any
    created_at: Any = None
    updated_at: Any = None
    parent_agent_name: str | None = None
    target_agent_name: str | None = None
    parent_run_status: str | None = None
    child_run_status: str | None = None
    child_sandbox_profile: str | None = None
    child_delegation_depth: int | None = None


def _max_delegation_depth() -> int:
    try:
        configured = int(os.getenv("IPX_MAX_DELEGATION_DEPTH", str(DEFAULT_MAX_DELEGATION_DEPTH)))
    except (TypeError, ValueError):
        configured = DEFAULT_MAX_DELEGATION_DEPTH
    return max(1, min(configured, MAX_DELEGATION_DEPTH))


def _delegation_timeout() -> float:
    try:
        configured = float(os.getenv("IPX_DELEGATION_TIMEOUT_SECONDS", str(DEFAULT_TIMEOUT_SECONDS)))
    except (TypeError, ValueError):
        configured = DEFAULT_TIMEOUT_SECONDS
    return max(5.0, min(configured, 900.0))


def _agent_row(db, tenant_id: str, agent_id: str):
    return db.execute(
        "SELECT id,name,status FROM agent_definitions WHERE id=? AND tenant_id=?",
        (agent_id, tenant_id),
    ).fetchone()


def _new_conversation(db, tenant_id: str, user_id: str, kb_id: str, title: str) -> str:
    conversation_id = str(uuid.uuid4())
    db.execute(
        "INSERT INTO agent_conversations(id,tenant_id,user_id,knowledge_base_id,title) VALUES(?,?,?,?,?)",
        (conversation_id, tenant_id, user_id, kb_id, title[:120]),
    )
    return conversation_id


def _append_message(
    db, tenant_id: str, conversation_id: str, run_id: str, role: str, content: str,
    citations: list | None = None,
) -> None:
    db.execute(
        "INSERT INTO agent_messages(id,tenant_id,conversation_id,run_id,role,content,citations_json,sequence_no) "
        "VALUES(?,?,?,?,?,?,?,COALESCE((SELECT MAX(sequence_no)+1 FROM agent_messages WHERE conversation_id=?),1))",
        (str(uuid.uuid4()), tenant_id, conversation_id, run_id, role, content,
         json.dumps(citations or [], ensure_ascii=False, default=str), conversation_id),
    )


def _create_parent_run(db, auth, agent_id: str, kb_id: str, question: str) -> tuple[str, str]:
    conversation_id = _new_conversation(db, auth["tenant"], auth["sub"], kb_id, question)
    run_id = str(uuid.uuid4())
    # 根运行的 root_run_id 就是自己；后代沿父链继承，整棵树一次等值查询可得。
    db.execute(
        "INSERT INTO agent_runs(id,tenant_id,user_id,agent_id,knowledge_base_id,conversation_id,"
        "question,status,allowed_tools,max_risk_level,root_run_id,delegation_depth,sandbox_profile) "
        "VALUES(?,?,?,?,?,?,?,'running',?,'CRITICAL',?,0,'standard')",
        (run_id, auth["tenant"], auth["sub"], agent_id, kb_id, conversation_id, question, [], run_id),
    )
    _append_message(db, auth["tenant"], conversation_id, run_id, "user", question)
    return run_id, conversation_id


def _create_child_run(
    db, auth, parent_run_id: str, root_run_id: str, target_agent_id: str, kb_id: str,
    question: str, depth: int, delegation_step_id: str,
) -> tuple[str, str]:
    """Create the REST child run through the shared, atomic path.

    ``services/agent_runtime.delegation.create_child_run`` owns child run
    creation for both the REST and the plan paths. Keeping a second copy here
    is how the two drift: this one used to skip ``agent_version_id`` and the
    idempotency key entirely, which the V099 ``ck_agent_runs_child_has_version``
    constraint now rejects outright.

    The conversation is created here because the caller needs its id to append
    the assistant message when the delegation finishes.
    """
    from services.agent_runtime.delegation import create_child_run

    conversation_id = _new_conversation(db, auth["tenant"], auth["sub"], kb_id, question)
    run_id, _created = create_child_run(
        db,
        tenant_id=auth["tenant"],
        user_id=auth["sub"],
        parent_run_id=parent_run_id,
        root_run_id=root_run_id,
        delegation_step_id=delegation_step_id,
        child_sequence=0,
        target_agent_id=target_agent_id,
        kb_id=kb_id,
        task=question,
        depth=depth,
        conversation_id=conversation_id,
    )
    return run_id, conversation_id


def _safe_rollback(db) -> None:
    try:
        db.rollback()
    except Exception:  # a rollback must never mask the original failure
        pass


def _finish_delegation(
    db, auth, delegation_id: str, parent_run_id: str, conversation_id: str, run_id: str,
    status: str, answer: str, error: str, duration_ms: int, citations: list | None,
) -> None:
    """Persist the terminal state on the delegation, its parent run and its message."""
    answer = answer or ""
    error = (error or "")[:1000]
    db.execute(
        "UPDATE agent_delegations SET status=?,answer=?,error=?,duration_ms=?,updated_at=CURRENT_TIMESTAMP "
        "WHERE id=?",
        (status, answer, error, duration_ms, delegation_id),
    )
    parent_status = "completed" if status == "completed" else "failed"
    db.execute(
        "UPDATE agent_runs SET status=?,answer=?,error=?,updated_at=CURRENT_TIMESTAMP WHERE id=?",
        (parent_status, answer, "" if status == "completed" else error, parent_run_id),
    )
    db.execute("DELETE FROM agent_messages WHERE run_id=? AND role='assistant'", (parent_run_id,))
    _append_message(
        db, auth["tenant"], conversation_id, parent_run_id, "assistant",
        answer or error or "委派未完成", citations,
    )
    audit(db, auth, "agent.delegate", "agent_delegation", delegation_id, {
        "parent_run_id": parent_run_id, "child_run_id": run_id, "status": status,
        "duration_ms": duration_ms,
    })
    db.commit()


def _mark_child_failed(db, child_run_id: str, error: str) -> None:
    db.execute(
        "UPDATE agent_runs SET status='failed',error=?,updated_at=CURRENT_TIMESTAMP "
        "WHERE id=? AND status NOT IN ('completed','failed')",
        (error[:1000], child_run_id),
    )


@router.post("/api/agents/{parent_agent_id}/delegate", status_code=201, response_model=DelegationResult, response_model_exclude_unset=True)
async def delegate_to_agent(
    parent_agent_id: str,
    body: AgentDelegateRequest,
    auth=Depends(current_user),
    db=Depends(get_db),
):
    """Run ``target_agent_id`` as a restricted child of ``parent_agent_id``.

    The delegating caller must be able to see the knowledge base, and both
    Agents must be active in the caller's tenant. The child is executed with a
    MEDIUM ceiling and without approval-required tools; a HIGH/CRITICAL tool
    bound to the target Agent is simply unavailable to the child.
    """
    def prepare() -> tuple:
        """校验双方 Agent 并登记父/子运行与委派记录；整段同步 DB 只做一次线程切换。"""
        parent = _agent_row(db, auth["tenant"], parent_agent_id)
        if not parent or parent["status"] != "active":
            raise HTTPException(422, "Parent Agent is unavailable")
        target = _agent_row(db, auth["tenant"], body.target_agent_id)
        if not target or target["status"] != "active":
            raise HTTPException(422, "Target Agent is unavailable")
        if str(parent["id"]) == str(target["id"]):
            raise HTTPException(422, "An Agent cannot delegate to itself")
        kb = db.execute(
            "SELECT id FROM knowledge_bases WHERE id=? AND tenant_id=?",
            (body.knowledge_base_id, auth["tenant"]),
        ).fetchone()
        if not kb:
            raise HTTPException(404, "Knowledge base not found")

        if body.parent_run_id:
            parent_run = db.execute(
                "SELECT * FROM agent_runs WHERE id=? AND tenant_id=? AND user_id=?",
                (body.parent_run_id, auth["tenant"], auth["sub"]),
            ).fetchone()
            if not parent_run:
                raise HTTPException(404, "Parent run not found")
            if str(parent_run["agent_id"]) != str(parent["id"]):
                raise HTTPException(422, "Parent run belongs to another Agent")
            parent_run_id = str(parent_run["id"])
            # 一棵任务树只认一个根：子运行沿父链继承 root_run_id。
            root_run_id = str(parent_run["root_run_id"] or parent_run_id)
            conversation_id = (
                str(parent_run["conversation_id"]) if parent_run["conversation_id"]
                else _new_conversation(db, auth["tenant"], auth["sub"], body.knowledge_base_id, body.question)
            )
            depth = int(parent_run["delegation_depth"] or 0)
        else:
            parent_run_id, conversation_id = _create_parent_run(
                db, auth, str(parent["id"]), body.knowledge_base_id, body.question,
            )
            root_run_id = parent_run_id
            depth = 0

        child_depth = depth + 1
        if child_depth > _max_delegation_depth():
            _safe_rollback(db)
            raise HTTPException(422, f"Delegation depth limit ({_max_delegation_depth()}) reached")

        # REST 委派没有计划步骤，合成一个步骤 id 作为幂等键的一部分。每次 REST 调用
        # 是一次新的委派，所以步骤 id 必须唯一，否则会误命中上一次的子运行。
        delegation_step_id = f"rest:{uuid.uuid4()}"
        child_run_id, _ = _create_child_run(
            db, auth, parent_run_id, root_run_id, str(target["id"]), body.knowledge_base_id,
            body.question, child_depth, delegation_step_id,
        )
        delegation_id = str(uuid.uuid4())
        db.execute(
            "INSERT INTO agent_delegations(id,tenant_id,parent_run_id,child_run_id,parent_agent_id,"
            "target_agent_id,knowledge_base_id,question,status,created_by) "
            "VALUES(?,?,?,?,?,?,?,?,'running',?)",
            (delegation_id, auth["tenant"], parent_run_id, child_run_id, str(parent["id"]),
             str(target["id"]), body.knowledge_base_id, body.question, auth["sub"]),
        )
        audit(db, auth, "agent.delegate.start", "agent_delegation", delegation_id, {
            "parent_agent_id": str(parent["id"]), "target_agent_id": str(target["id"]),
            "parent_run_id": parent_run_id, "child_run_id": child_run_id, "depth": child_depth,
        })
        db.commit()
        return parent, target, parent_run_id, conversation_id, child_run_id, delegation_id

    parent, target, parent_run_id, conversation_id, child_run_id, delegation_id = (
        await run_in_threadpool(prepare)
    )

    timeout = _delegation_timeout()
    started = time.monotonic()
    status, answer, error, child_status, citations, steps, approval_id = (
        "failed", "", "", "failed", [], [], None,
    )

    def record_failure(error: str) -> None:
        _safe_rollback(db)
        _mark_child_failed(db, child_run_id, error)
        _finish_delegation(
            db, auth, delegation_id, parent_run_id, conversation_id, child_run_id,
            "failed", "", error, int((time.monotonic() - started) * 1000), [],
        )

    try:
        result = await asyncio.wait_for(
            execute_agent_run(
                body.knowledge_base_id,
                QueryRequest(question=body.question, limit=body.limit, agent_id=str(target["id"])),
                auth, db,
                existing_run_id=child_run_id,
                tool_policy={
                    "allowed_tools": [],
                    "max_risk_level": "MEDIUM",
                    "exclude_approval_required": True,
                },
            ),
            timeout=timeout,
        )
        child_status = result.get("status") or "completed"
        answer = result.get("answer") or ""
        citations = result.get("citations") or []
        steps = result.get("steps") or []
        approval_id = result.get("approval_id")
        if child_status == "completed":
            status = "completed"
        elif child_status == "waiting_approval":
            status = "blocked"
            error = "Child run was blocked by the approval gate"
        else:
            error = f"Child run finished with status {child_status}"
    except asyncio.TimeoutError:
        error = f"Delegation timed out after {timeout:g}s"
        await run_in_threadpool(record_failure, error)
        raise HTTPException(504, error) from None
    except HTTPException as http_error:
        error = str(http_error.detail)[:1000]
        await run_in_threadpool(record_failure, error)
        raise
    except Exception as unexpected:  # noqa: BLE001 - record it before surfacing
        error = str(unexpected)[:1000]
        await run_in_threadpool(record_failure, error)
        raise HTTPException(502, f"Delegation failed: {error}") from unexpected

    duration_ms = int((time.monotonic() - started) * 1000)

    def finish() -> None:
        _finish_delegation(
            db, auth, delegation_id, parent_run_id, conversation_id, child_run_id,
            status, answer, error, duration_ms, citations,
        )

    await run_in_threadpool(finish)
    return {
        "delegation_id": delegation_id,
        "parent_run_id": parent_run_id,
        "child_run_id": child_run_id,
        "parent_agent_id": str(parent["id"]),
        "target_agent_id": str(target["id"]),
        "status": status,
        "child_status": child_status,
        "answer": answer,
        "citations": citations,
        "steps": steps,
        "error": error,
        "approval_id": approval_id,
        "duration_ms": duration_ms,
    }


@router.get("/api/agent/delegations", response_model=list[DelegationRecord], response_model_exclude_unset=True)
def list_delegations(limit: int = 100, auth=Depends(current_user), db=Depends(get_db)):
    """The delegation ledger, newest first, for the Admin console."""
    require_admin(db, auth)
    limit = min(max(limit, 1), 500)
    rows = db.execute(
        "SELECT d.id,d.parent_run_id,d.child_run_id,d.parent_agent_id,d.target_agent_id,"
        "d.knowledge_base_id,d.question,d.status,d.answer,d.error,d.duration_ms,d.created_by,"
        "d.created_at,d.updated_at,pa.name AS parent_agent_name,ta.name AS target_agent_name,"
        "p.status AS parent_run_status,c.status AS child_run_status,"
        "c.sandbox_profile AS child_sandbox_profile,c.delegation_depth AS child_delegation_depth "
        "FROM agent_delegations d "
        "LEFT JOIN agent_definitions pa ON pa.id=d.parent_agent_id AND pa.tenant_id=d.tenant_id "
        "LEFT JOIN agent_definitions ta ON ta.id=d.target_agent_id AND ta.tenant_id=d.tenant_id "
        "LEFT JOIN agent_runs p ON p.id=d.parent_run_id AND p.tenant_id=d.tenant_id "
        "LEFT JOIN agent_runs c ON c.id=d.child_run_id AND c.tenant_id=d.tenant_id "
        "WHERE d.tenant_id=? ORDER BY d.created_at DESC LIMIT ?",
        (auth["tenant"], limit),
    ).fetchall()
    return [dict(row) for row in rows]
