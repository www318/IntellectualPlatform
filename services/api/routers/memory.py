"""Agent long-term memories: owner-scoped storage and admin inspection."""
from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, ConfigDict

from services.agent_runtime import memory as memory_service
from services.api.database import get_db
from services.api.routers.common import audit, require_admin
from services.api.routers.models import MemoryCreateRequest, MemoryUpdateRequest
from services.api.security import current_user

router = APIRouter()


class MemoryView(BaseModel):
    """One ``agent_memories`` row as built by ``_view(row)`` / ``load_memories``."""

    model_config = ConfigDict(extra="allow")

    id: str | None = None
    tenant_id: str | None = None
    user_id: str | None = None
    agent_id: str | None = None
    conversation_id: str | None = None
    run_id: str | None = None
    kind: str
    content: str
    confidence: float | None = None
    source: str
    status: str
    expires_at: Any = None
    created_at: Any = None
    updated_at: Any = None
    valid_from: Any = None
    valid_to: Any = None
    tx_from: Any = None
    tx_to: Any = None
    superseded_by: Any = None
    user_email: str | None = None


def _view(row) -> dict:
    item = dict(row)
    for key in ("id", "user_id", "agent_id", "conversation_id", "run_id"):
        item[key] = str(item[key]) if item[key] else None
    return item


@router.get("/api/memories/me", response_model=list[MemoryView], response_model_exclude_unset=True)
def list_my_memories(
    agent_id: str | None = Query(default=None),
    limit: int = Query(default=50, ge=1, le=100),
    auth=Depends(current_user),
    db=Depends(get_db),
):
    return memory_service.load_memories(
        db, auth["tenant"], auth["sub"], agent_id, limit, all_agents=not agent_id,
    )


@router.get("/api/memories", response_model=list[MemoryView], response_model_exclude_unset=True)
def list_tenant_memories(
    user_id: str | None = None,
    agent_id: str | None = None,
    include_deleted: bool = False,
    limit: int = Query(default=100, ge=1, le=500),
    auth=Depends(current_user),
    db=Depends(get_db),
):
    """Admin inspection across the tenant; never used by the runtime."""
    require_admin(db, auth)
    clauses = ["m.tenant_id=?"]
    params: list = [auth["tenant"]]
    if not include_deleted:
        clauses.append("m.status='active'")
    if user_id:
        clauses.append("m.user_id=?")
        params.append(user_id)
    if agent_id:
        clauses.append("m.agent_id=?")
        params.append(agent_id)
    rows = db.execute(
        "SELECT m.id,m.user_id,m.agent_id,m.conversation_id,m.run_id,m.kind,m.content,"
        "m.confidence,m.source,m.status,m.expires_at,m.created_at,m.updated_at,"
        "m.valid_from,m.valid_to,m.tx_from,m.tx_to,m.superseded_by,u.email AS user_email "
        "FROM agent_memories m LEFT JOIN users u ON u.id=m.user_id AND u.tenant_id=m.tenant_id "
        f"WHERE {' AND '.join(clauses)} ORDER BY m.created_at DESC LIMIT ?",
        (*params, limit),
    ).fetchall()
    return [_view(row) for row in rows]


@router.post("/api/memories", status_code=201, response_model=MemoryView, response_model_exclude_unset=True)
def create_memory(body: MemoryCreateRequest, auth=Depends(current_user), db=Depends(get_db)):
    if body.agent_id:
        agent = db.execute(
            "SELECT 1 FROM agent_definitions WHERE id=? AND tenant_id=? AND status='active'",
            (body.agent_id, auth["tenant"]),
        ).fetchone()
        if not agent:
            raise HTTPException(422, "agent_id is not an active Agent of this tenant")
    expires_at = body.expires_at
    if expires_at is not None:
        if expires_at.tzinfo is None:
            expires_at = expires_at.replace(tzinfo=UTC)
        if expires_at <= datetime.now(UTC):
            raise HTTPException(422, "expires_at must be in the future")
    memory_id = memory_service.store_memory(
        db, auth["tenant"], auth["sub"], body.content,
        kind=body.kind, agent_id=body.agent_id, confidence=body.confidence,
        source="explicit", expires_at=expires_at,
    )
    if not memory_id:
        raise HTTPException(409, "An identical active memory already exists")
    audit(db, auth, "memory.create", "memory", memory_id, {
        "kind": body.kind, "agent_id": body.agent_id,
    })
    db.commit()
    row = db.execute(
        "SELECT id,user_id,agent_id,conversation_id,run_id,kind,content,confidence,source,"
        "status,expires_at,created_at,updated_at,valid_from,valid_to,tx_from,tx_to,superseded_by "
        "FROM agent_memories WHERE id=? AND tenant_id=?",
        (memory_id, auth["tenant"]),
    ).fetchone()
    return _view(row)


@router.patch("/api/memories/{memory_id}", status_code=200, response_model=MemoryView, response_model_exclude_unset=True)
def revise_memory(memory_id: str, body: MemoryUpdateRequest, auth=Depends(current_user), db=Depends(get_db)):
    """版本化编辑：旧版本收口保留，新版本另起一行（``superseded_by`` 串联）。"""
    row = db.execute(
        "SELECT id,user_id FROM agent_memories WHERE id=? AND tenant_id=?",
        (memory_id, auth["tenant"]),
    ).fetchone()
    if not row:
        raise HTTPException(404, "Memory not found")
    if str(row["user_id"]) != str(auth["sub"]):
        require_admin(db, auth)
    expires_at = body.expires_at
    if expires_at is not None:
        if expires_at.tzinfo is None:
            expires_at = expires_at.replace(tzinfo=UTC)
        if expires_at <= datetime.now(UTC):
            raise HTTPException(422, "expires_at must be in the future")
    try:
        new_id = memory_service.revise_memory(
            db, auth["tenant"], str(row["user_id"]), memory_id, body.content,
            kind=body.kind, expires_at=expires_at,
        )
    except LookupError:
        raise HTTPException(409, "Memory is already closed") from None
    audit(db, auth, "memory.revise", "memory", new_id, {"revises": memory_id})
    db.commit()
    updated = db.execute(
        "SELECT id,user_id,agent_id,conversation_id,run_id,kind,content,confidence,source,"
        "status,expires_at,created_at,updated_at,valid_from,valid_to,tx_from,tx_to,superseded_by "
        "FROM agent_memories WHERE id=? AND tenant_id=?",
        (new_id, auth["tenant"]),
    ).fetchone()
    return _view(updated)


@router.delete("/api/memories/{memory_id}", status_code=204)
def delete_memory(memory_id: str, auth=Depends(current_user), db=Depends(get_db)):
    row = db.execute(
        "SELECT id,user_id FROM agent_memories WHERE id=? AND tenant_id=?",
        (memory_id, auth["tenant"]),
    ).fetchone()
    if not row:
        raise HTTPException(404, "Memory not found")
    if str(row["user_id"]) != str(auth["sub"]):
        require_admin(db, auth)
    # 删除是收口而不是抹除：tx_to 关闭记录区间，行保留供审计回放。
    db.execute(
        "UPDATE agent_memories SET status='deleted',tx_to=now(),updated_at=now() "
        "WHERE id=? AND tenant_id=? AND tx_to IS NULL",
        (memory_id, auth["tenant"]),
    )
    # E2E-06-03：撤销记忆时来源同步失效，避免"已撤销"的经验仍被当成有效依据。
    db.execute(
        "UPDATE memory_provenance SET status='REVOKED',updated_at=now() "
        "WHERE tenant_id=? AND memory_id=? AND status='ACTIVE'",
        (auth["tenant"], memory_id),
    )
    # E2E-06-04：撤销后项目级经验必须停止注入。
    db.execute(
        "UPDATE context_conventions SET status='archived',updated_at=now() "
        "WHERE tenant_id=? AND source_ref=? AND status='active'",
        (auth["tenant"], f"memory:{memory_id}"),
    )
    audit(db, auth, "memory.delete", "memory", memory_id, {})
    db.commit()
