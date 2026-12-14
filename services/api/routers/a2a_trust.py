"""A2A Trust Center 管理面：信任策略的创建、审批、停用、撤销与授权判断诊断。

创建与批准是两个动作：谁建谁生效会让审批形同虚设。所有写操作要求租户管理员，
跨租户读取一律 404——策略是否存在本身就是不该泄露的信息。
"""
from __future__ import annotations

from datetime import datetime
from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, ConfigDict, Field

from services.a2a import trust
from services.api.database import get_db
from services.api.routers.common import audit, require_admin
from services.api.security import current_user

router = APIRouter()


class PolicyRequest(BaseModel):
    organization_id: str
    agent_id: str | None = None
    skill_id: str | None = None
    allowed_skills: list[str] = Field(default_factory=list)
    denied_skills: list[str] = Field(default_factory=list)
    data_sharing: dict[str, bool] = Field(default_factory=dict)
    limits: dict = Field(default_factory=dict)
    allow_files: bool = False
    allow_async: bool = True
    allow_push: bool = False
    expires_at: datetime | None = None


class EvaluateRequest(BaseModel):
    organization_id: str
    agent_id: str
    skill_id: str = ""
    data_classification: Literal["public", "internal", "restricted"] = "public"


# --- response models -------------------------------------------------------
# Shapes follow services/a2a/trust.py (``_policy(row)`` / ``Decision``).
# ``extra="allow"`` plus ``response_model_exclude_unset`` keeps the wire format
# exactly as before.


class TrustPolicyView(BaseModel):
    """One row from ``a2a_trust_policies`` (JSONB columns parsed)."""

    model_config = ConfigDict(extra="allow")

    id: str
    tenant_id: str
    organization_id: str
    agent_id: str | None = None
    skill_id: str | None = None
    status: str
    allowed_skills: list[str]
    denied_skills: list[str]
    data_sharing: dict[str, bool]
    limits: dict[str, Any]
    allow_files: bool
    allow_async: bool
    allow_push: bool
    card_fingerprint: str
    review_reason: str
    created_by: str | None = None
    approved_by: str | None = None
    approved_at: Any = None
    revoked_at: Any = None
    created_at: Any = None
    updated_at: Any = None
    expires_at: Any = None


class TrustPolicyListResponse(BaseModel):
    model_config = ConfigDict(extra="allow")

    policies: list[TrustPolicyView]


class TrustEvaluationResponse(BaseModel):
    """Result of ``trust.evaluate`` exposed by the read-only diagnostic."""

    model_config = ConfigDict(extra="allow")

    allowed: bool
    reason: str
    policy_id: str | None = None


@router.get(
    "/api/a2a/trust-policies",
    response_model=TrustPolicyListResponse,
    response_model_exclude_unset=True,
)
def list_policies(organization_id: str | None = Query(default=None),
                  auth=Depends(current_user), db=Depends(get_db)):
    return {"policies": trust.list_policies(db, auth["tenant"], organization_id)}


@router.get(
    "/api/a2a/trust-policies/{policy_id}",
    response_model=TrustPolicyView,
    response_model_exclude_unset=True,
)
def get_policy(policy_id: str, auth=Depends(current_user), db=Depends(get_db)):
    policy = trust.get_policy(db, auth["tenant"], policy_id)
    if policy is None:
        raise HTTPException(404, "Trust policy not found")
    return policy


@router.post(
    "/api/a2a/trust-policies",
    response_model=TrustPolicyView,
    response_model_exclude_unset=True,
)
def create_policy(body: PolicyRequest, auth=Depends(current_user), db=Depends(get_db)):
    """新建待审核的信任策略；创建后不生效，必须再批准。"""
    require_admin(db, auth)
    try:
        policy = trust.create_policy(
            db,
            tenant_id=auth["tenant"],
            organization_id=body.organization_id,
            agent_id=body.agent_id,
            skill_id=body.skill_id,
            allowed_skills=body.allowed_skills,
            denied_skills=body.denied_skills,
            data_sharing=body.data_sharing,
            limits=body.limits,
            allow_files=body.allow_files,
            allow_async=body.allow_async,
            allow_push=body.allow_push,
            expires_at=body.expires_at,
            created_by=auth["sub"],
        )
    except trust.TrustError as error:
        raise HTTPException(422, str(error)) from error
    audit(db, auth, "a2a.trust_policy.created", "a2a_trust_policy", policy["id"],
          {"organization_id": body.organization_id, "agent_id": body.agent_id,
           "skill_id": body.skill_id, "allowed_skills": body.allowed_skills,
           "denied_skills": body.denied_skills})
    db.commit()
    return policy


@router.post(
    "/api/a2a/trust-policies/{policy_id}/approve",
    response_model=TrustPolicyView,
    response_model_exclude_unset=True,
)
def approve_policy(policy_id: str, auth=Depends(current_user), db=Depends(get_db)):
    require_admin(db, auth)
    try:
        policy = trust.approve_policy(
            db, tenant_id=auth["tenant"], policy_id=policy_id, approved_by=auth["sub"]
        )
    except trust.TrustError as error:
        raise HTTPException(422, str(error)) from error
    audit(db, auth, "a2a.trust_policy.approved", "a2a_trust_policy", policy_id,
          {"card_fingerprint": policy["card_fingerprint"]})
    db.commit()
    return policy


@router.post(
    "/api/a2a/trust-policies/{policy_id}/suspend",
    response_model=TrustPolicyView,
    response_model_exclude_unset=True,
)
def suspend_policy(policy_id: str, auth=Depends(current_user), db=Depends(get_db)):
    require_admin(db, auth)
    try:
        policy = trust.suspend_policy(db, tenant_id=auth["tenant"], policy_id=policy_id)
    except trust.TrustError as error:
        raise HTTPException(404, str(error)) from error
    audit(db, auth, "a2a.trust_policy.suspended", "a2a_trust_policy", policy_id, {})
    db.commit()
    return policy


@router.post(
    "/api/a2a/trust-policies/{policy_id}/revoke",
    response_model=TrustPolicyView,
    response_model_exclude_unset=True,
)
def revoke_policy(policy_id: str, auth=Depends(current_user), db=Depends(get_db)):
    """撤销信任。撤销立即生效且不可逆。"""
    require_admin(db, auth)
    try:
        policy = trust.revoke_policy(db, tenant_id=auth["tenant"], policy_id=policy_id)
    except trust.TrustError as error:
        raise HTTPException(404, str(error)) from error
    audit(db, auth, "a2a.trust_policy.revoked", "a2a_trust_policy", policy_id, {})
    db.commit()
    return policy


@router.post(
    "/api/a2a/trust-policies/evaluate",
    response_model=TrustEvaluationResponse,
    response_model_exclude_unset=True,
)
def evaluate(body: EvaluateRequest, auth=Depends(current_user), db=Depends(get_db)):
    """按当前策略判断一次跨组织调用是否被授权。

    这是只读诊断：与 A2A Server / Client 将来调用的判断函数是同一个，
    因此这里看到的结果就是真实授权结果。
    """
    require_admin(db, auth)
    decision = trust.evaluate(
        db,
        tenant_id=auth["tenant"],
        organization_id=body.organization_id,
        agent_id=body.agent_id,
        skill_id=body.skill_id,
        data_classification=body.data_classification,
    )
    return {"allowed": decision.allowed, "reason": decision.reason, "policy_id": decision.policy_id}
