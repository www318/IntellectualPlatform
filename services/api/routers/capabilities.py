"""能力中心：普通用户可访问的技能与工具目录、运行前能力解析。"""
from __future__ import annotations

import json

from fastapi import APIRouter, Depends, HTTPException, Query

from services.agent_runtime.capabilities import resolve_capabilities
from services.api.database import get_db
from services.api.routers.models import CapabilityResolveRequest
from services.api.security import current_user

router = APIRouter()


def _ensure_agent(db, tenant_id: str, agent_id: str | None) -> None:
    if not agent_id:
        return
    row = db.execute(
        "SELECT id FROM agent_definitions WHERE id=? AND tenant_id=?",
        (agent_id, tenant_id),
    ).fetchone()
    if not row:
        raise HTTPException(404, "Agent not found")


@router.get("/api/capabilities")
def list_capabilities(
    agent_id: str | None = Query(default=None),
    auth=Depends(current_user),
    db=Depends(get_db),
):
    """当前用户可见的能力目录；与管理员配置接口分离，普通用户也能读取。"""
    _ensure_agent(db, auth["tenant"], agent_id)
    return resolve_capabilities(db, auth["tenant"], auth["sub"], agent_id=agent_id)


@router.post("/api/capabilities/resolve")
def resolve_capability_snapshot(
    body: CapabilityResolveRequest,
    auth=Depends(current_user),
    db=Depends(get_db),
):
    """按一条问题与技能选择解析有效能力，供运行开始前后解释原因。"""
    _ensure_agent(db, auth["tenant"], body.agent_id)
    return resolve_capabilities(
        db,
        auth["tenant"],
        auth["sub"],
        agent_id=body.agent_id,
        question=body.question,
        selection=body.skill_selection.model_dump(),
    )


@router.get("/api/runs/{run_id}/capabilities")
def run_capability_snapshot(
    run_id: str,
    auth=Depends(current_user),
    db=Depends(get_db),
):
    """某次 Run 启动时固化的能力快照（G21）：技能版本钉定与工具可用状态。"""
    row = db.execute(
        "SELECT id,agent_id,definition_snapshot,capability_snapshot_json,created_at "
        "FROM agent_runs WHERE id=? AND tenant_id=?",
        (run_id, auth["tenant"]),
    ).fetchone()
    if row is None:
        raise HTTPException(404, "Run not found")
    snapshot = row["capability_snapshot_json"]
    return {
        "run_id": row["id"],
        "agent_id": row["agent_id"],
        "created_at": row["created_at"],
        "capabilities": json.loads(snapshot) if snapshot else None,
    }
