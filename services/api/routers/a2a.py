"""A2A 管理面：外部 Agent 的发现、登记、Card 刷新与健康探测。

这里只有 IPX 自己的管理 API。A2A 标准协议端点（Agent Card 发布、Message /
Task / Artifact / Streaming）由 ``services/a2a/server`` 实现并挂在 ``/a2a``
下：外部 Agent 走 ``/a2a/{tenant_slug}/rpc``，本路由不参与协议调用。

写操作全部要求租户管理员：跨组织 Agent 注册表决定后续能与谁通信，不是普通
用户可以改写的配置。登记本身不产生信任，Agent 一律停留在 ``discovered``。
"""
from __future__ import annotations

import time
from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, ConfigDict, Field
from starlette.concurrency import run_in_threadpool

from services.a2a import discovery, protocol, registry, trust
from services.api.database import get_db
from services.api.routers.common import audit, require_admin
from services.api.security import current_user

router = APIRouter()


class DiscoverRequest(BaseModel):
    url: str = Field(min_length=8, max_length=2048, description="Agent 根地址或完整的 Agent Card 地址")


class RegisterRequest(BaseModel):
    card: dict = Field(description="对方提供的 Agent Card 原文（协议原生 camelCase JSON）")
    source: Literal["manual", "admin", "partner", "registry"] = "manual"
    source_url: str | None = Field(
        default=None, max_length=2048,
        description="该 Card 的发现地址；提供后才可以刷新与健康探测",
    )


# --- response models -------------------------------------------------------
# Shapes follow services/a2a/registry.py. ``extra="allow"`` plus
# ``response_model_exclude_unset`` keeps the wire format exactly as before.


class AgentSummary(BaseModel):
    """One row from ``a2a_agents`` as returned by ``registry.list_agents``."""

    model_config = ConfigDict(extra="allow")

    id: str
    tenant_id: str
    agent_name: str
    agent_description: str
    agent_version: str
    agent_type: str
    registration_source: str
    status: str
    organization_id: str | None = None
    created_by: str | None = None
    created_at: Any = None
    updated_at: Any = None


class AgentInterface(BaseModel):
    """One row from ``a2a_agent_interfaces`` (``transport_config`` parsed)."""

    model_config = ConfigDict(extra="allow")

    id: str
    tenant_id: str
    agent_id: str
    endpoint_url: str
    protocol_binding: str
    protocol_version: str
    transport_config: dict[str, Any]
    priority: int
    status: str
    created_at: Any = None


class AgentSkill(BaseModel):
    """One row from ``a2a_agent_skills`` (JSON lists parsed)."""

    model_config = ConfigDict(extra="allow")

    id: str
    tenant_id: str
    agent_id: str
    skill_id: str
    name: str
    description: str
    tags: list[str]
    input_modes: list[str]
    output_modes: list[str]


class AgentCardVersion(BaseModel):
    """Latest Agent Card version attached to an agent."""

    model_config = ConfigDict(extra="allow")

    card_json: dict[str, Any]
    card_hash: str
    material_fingerprint: str
    version: str
    source_url: str
    fetched_at: Any = None
    expires_at: Any = None


class AgentHealth(BaseModel):
    """Latest health probe result stored for an agent."""

    model_config = ConfigDict(extra="allow")

    health_status: str
    last_checked_at: Any = None
    latency_ms: int | None = None
    last_error: str


class AgentDetail(AgentSummary):
    """Agent detail returned by ``registry.get_agent``."""

    interfaces: list[AgentInterface]
    skills: list[AgentSkill]
    card: AgentCardVersion | None = None
    health: AgentHealth | None = None


class AgentListResponse(BaseModel):
    model_config = ConfigDict(extra="allow")

    agents: list[AgentSummary]


class AgentRegistrationResult(BaseModel):
    """What ``registry.register_card`` reports for register/discover/refresh."""

    model_config = ConfigDict(extra="allow")

    agent_id: str
    created: bool
    card_changed: bool
    endpoints_changed: bool
    card_hash: str
    material_fingerprint: str
    material_changes: list[str]


class AgentHealthCheckResponse(BaseModel):
    model_config = ConfigDict(extra="allow")

    agent_id: str
    healthy: bool
    latency_ms: int
    error: str


@router.get("/api/a2a/agents", response_model=AgentListResponse, response_model_exclude_unset=True)
def list_agents(
    query: str | None = Query(default=None, max_length=200),
    status: str | None = Query(default=None),
    source: str | None = Query(default=None),
    limit: int = Query(default=50, ge=1, le=registry.MAX_LIST_LIMIT),
    auth=Depends(current_user),
    db=Depends(get_db),
):
    """已登记的外部 Agent；``query`` 同时匹配名称、描述与技能。"""
    return {
        "agents": registry.list_agents(
            db, auth["tenant"], query=query, status=status, source=source, limit=limit
        )
    }


@router.get(
    "/api/a2a/agents/{agent_id}",
    response_model=AgentDetail,
    response_model_exclude_unset=True,
)
def get_agent(agent_id: str, auth=Depends(current_user), db=Depends(get_db)):
    agent = registry.get_agent(db, auth["tenant"], agent_id)
    if agent is None:
        raise HTTPException(404, "Agent not found")
    return agent


@router.post(
    "/api/a2a/agents/discover",
    response_model=AgentRegistrationResult,
    response_model_exclude_unset=True,
)
async def discover_agent(body: DiscoverRequest, auth=Depends(current_user), db=Depends(get_db)):
    """按标准发现入口取回 Agent Card 并登记为未信任的候选。"""
    await run_in_threadpool(require_admin, db, auth)
    url = discovery.card_url(body.url)
    card = await _fetch_card(url)

    def _register() -> dict:
        """登记 Card 与信任复核的同步段。"""
        result = registry.register_card(
            db,
            tenant_id=auth["tenant"],
            card=card,
            source="discovery",
            source_url=url,
            created_by=auth["sub"],
        )
        audit(db, auth, "a2a.agent.discovered", "a2a_agent", result["agent_id"],
              {"url": url, "created": result["created"], "card_hash": result["card_hash"],
               "material_changes": result["material_changes"],
               "trust_policies_reopened": _review_trust_after_change(db, auth, result)})
        db.commit()
        return result

    return await run_in_threadpool(_register)


@router.post(
    "/api/a2a/agents/register",
    response_model=AgentRegistrationResult,
    response_model_exclude_unset=True,
)
def register_agent(body: RegisterRequest, auth=Depends(current_user), db=Depends(get_db)):
    """登记一份已拿到的 Agent Card（线下交换、合作伙伴提供）。"""
    require_admin(db, auth)
    try:
        card = protocol.card_from_dict(body.card)
    except protocol.InvalidAgentCard as error:
        raise HTTPException(422, str(error)) from error
    result = registry.register_card(
        db,
        tenant_id=auth["tenant"],
        card=card,
        source=body.source,
        source_url=(body.source_url or "").strip(),
        created_by=auth["sub"],
    )
    audit(db, auth, "a2a.agent.registered", "a2a_agent", result["agent_id"],
          {"source": body.source, "created": result["created"], "card_hash": result["card_hash"],
           "material_changes": result["material_changes"],
           "trust_policies_reopened": _review_trust_after_change(db, auth, result)})
    db.commit()
    return result


@router.post(
    "/api/a2a/agents/{agent_id}/refresh",
    response_model=AgentRegistrationResult,
    response_model_exclude_unset=True,
)
async def refresh_agent_card(agent_id: str, auth=Depends(current_user), db=Depends(get_db)):
    """重新取回 Agent Card；能力或端点变化会留下新版本并可被检出。"""
    source_url = await run_in_threadpool(_authorized_source, db, auth, agent_id)
    card = await _fetch_card(source_url)

    def _register() -> dict:
        """登记新 Card 版本与信任复核的同步段。"""
        result = registry.register_card(
            db,
            tenant_id=auth["tenant"],
            card=card,
            source="discovery",
            source_url=source_url,
            agent_id=agent_id,
        )
        audit(db, auth, "a2a.agent.card_refreshed", "a2a_agent", agent_id,
              {"url": source_url, "card_changed": result["card_changed"],
               "endpoints_changed": result["endpoints_changed"], "card_hash": result["card_hash"],
               "material_changes": result["material_changes"],
               "trust_policies_reopened": _review_trust_after_change(db, auth, result)})
        db.commit()
        return result

    return await run_in_threadpool(_register)


@router.post(
    "/api/a2a/agents/{agent_id}/health-check",
    response_model=AgentHealthCheckResponse,
    response_model_exclude_unset=True,
)
async def check_agent_health(agent_id: str, auth=Depends(current_user), db=Depends(get_db)):
    """探测 Agent Card 是否可达；只记录结果，不重新登记、不改变信任状态。"""
    source_url = await run_in_threadpool(_authorized_source, db, auth, agent_id)
    started = time.perf_counter()
    try:
        await discovery.fetch_agent_card(source_url)
        healthy, error = True, ""
    except discovery.DiscoveryError as failure:
        healthy, error = False, str(failure)
    latency_ms = int((time.perf_counter() - started) * 1000)

    def _record() -> dict:
        """落健康结果与审计的同步段。"""
        registry.record_health(db, auth["tenant"], agent_id, healthy=healthy, latency_ms=latency_ms, error=error)
        audit(db, auth, "a2a.agent.health_checked", "a2a_agent", agent_id,
              {"url": source_url, "healthy": healthy, "latency_ms": latency_ms})
        db.commit()
        return {"agent_id": agent_id, "healthy": healthy, "latency_ms": latency_ms, "error": error}

    return await run_in_threadpool(_record)


async def _fetch_card(url: str):
    try:
        data = await discovery.fetch_agent_card(url)
        return protocol.card_from_dict(data)
    except (discovery.DiscoveryError, protocol.InvalidAgentCard) as error:
        raise HTTPException(400, str(error)) from error


def _review_trust_after_change(db, auth, result: dict) -> int:
    """Card 发生实质性变更后，把相关信任策略打回待审核。

    登记层只负责发现变化；是否需要重新授权由 Trust Center 决定，两者不互相
    感知对方的内部结构。
    """
    return trust.review_after_card_change(
        db,
        tenant_id=auth["tenant"],
        agent_id=result["agent_id"],
        fingerprint=result["material_fingerprint"],
        changes=result["material_changes"],
    )


def _card_source_url(db, tenant_id: str, agent_id: str) -> str:
    agent = registry.get_agent(db, tenant_id, agent_id)
    if agent is None:
        raise HTTPException(404, "Agent not found")
    source_url = (agent["card"] or {}).get("source_url") or ""
    if not source_url:
        raise HTTPException(400, "该 Agent 没有可重新发现的地址")
    return source_url


def _authorized_source(db, auth, agent_id: str) -> str:
    """管理员校验加发现地址读取的同步段（refresh / health-check 共用）。"""
    require_admin(db, auth)
    return _card_source_url(db, auth["tenant"], agent_id)
