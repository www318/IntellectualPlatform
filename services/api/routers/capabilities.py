"""能力中心：普通用户可访问的技能与工具目录、运行前能力解析。"""
from __future__ import annotations

import json
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, ConfigDict

from services.agent_runtime.capabilities import resolve_capabilities
from services.api.database import get_db
from services.api.routers.models import CapabilityResolveRequest
from services.api.security import current_user

router = APIRouter()


# --- response models -------------------------------------------------------
# Shapes follow services/agent_runtime/capabilities.py (``resolve_capabilities`` /
# ``_skill_item`` / ``_tool_item`` / ``snapshot_payload``). ``extra="allow"`` and
# ``response_model_exclude_unset=True`` keep the wire format identical.


class CapabilityReason(BaseModel):
    model_config = ConfigDict(extra="allow")

    code: str
    message: str


class SkillCapabilityItem(BaseModel):
    model_config = ConfigDict(extra="allow")

    id: str
    kind: str
    name: str
    description: str
    source: str
    location: str
    status: str
    reasons: list[CapabilityReason] = []
    requires_approval: bool
    version: int
    scope: str | None = None
    enabled: bool | None = None
    status_detail: str | None = None
    content_digest: str | None = None
    truncated: bool | None = None
    required_tools: list[str] | None = None


class SelectedSkill(BaseModel):
    model_config = ConfigDict(extra="allow")

    id: str
    name: str
    description: str
    version: int
    content_digest: str
    body: str
    truncated: bool
    scope: str
    pinned: bool
    required_tools: list[str] = []


class SkillSelectionSnapshot(BaseModel):
    model_config = ConfigDict(extra="allow")

    enabled: bool
    mode: str
    limit: int
    items: list[SkillCapabilityItem] = []
    selected: list[str] = []
    selected_skills: list[SelectedSkill] = []
    reasons: list[CapabilityReason] = []


class ToolCapabilityItem(BaseModel):
    model_config = ConfigDict(extra="allow")

    id: str
    kind: str
    name: str
    description: str
    source: str
    location: str
    status: str
    reasons: list[CapabilityReason] = []
    requires_approval: bool
    version: str
    enabled: bool
    risk_level: str
    transport: str
    server_id: str | None = None
    remote_name: str
    endpoint_url: str
    binding_count: int
    input_schema: dict[str, Any] = {}


class CapabilitySummary(BaseModel):
    model_config = ConfigDict(extra="allow")

    available: int
    requires_approval: int
    unavailable: int
    skills_selected: int


class CapabilitySnapshot(BaseModel):
    model_config = ConfigDict(extra="allow")

    skills: SkillSelectionSnapshot
    tools: list[ToolCapabilityItem] = []
    summary: CapabilitySummary
    generated_at: str


class RunCapabilitySnapshot(BaseModel):
    model_config = ConfigDict(extra="allow")

    run_id: str
    agent_id: str | None = None
    created_at: Any = None
    capabilities: Any = None


def _ensure_agent(db, tenant_id: str, agent_id: str | None) -> None:
    if not agent_id:
        return
    row = db.execute(
        "SELECT id FROM agent_definitions WHERE id=? AND tenant_id=?",
        (agent_id, tenant_id),
    ).fetchone()
    if not row:
        raise HTTPException(404, "Agent not found")


@router.get("/api/capabilities", response_model=CapabilitySnapshot, response_model_exclude_unset=True)
def list_capabilities(
    agent_id: str | None = Query(default=None),
    auth=Depends(current_user),
    db=Depends(get_db),
):
    """当前用户可见的能力目录；与管理员配置接口分离，普通用户也能读取。"""
    _ensure_agent(db, auth["tenant"], agent_id)
    return resolve_capabilities(db, auth["tenant"], auth["sub"], agent_id=agent_id)


@router.post("/api/capabilities/resolve", response_model=CapabilitySnapshot, response_model_exclude_unset=True)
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


@router.get("/api/runs/{run_id}/capabilities", response_model=RunCapabilitySnapshot, response_model_exclude_unset=True)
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
