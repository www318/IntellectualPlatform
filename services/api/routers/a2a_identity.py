"""A2A 组织身份管理面：合作组织、OAuth 客户端、凭证引用与令牌校验诊断。

凭证只存环境变量名引用，真实密钥由容器注入；本路由永远不接收、不返回密钥原文。
令牌校验端点是管理面诊断入口：未来的 A2A Server 会直接调用同一个
``identity.validate_access_token``，这里只是让管理员能提前验证对方令牌。
"""
from __future__ import annotations

from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict, Field

from services.a2a import identity, registry
from services.api.database import get_db
from services.api.routers.a2a import AgentDetail
from services.api.routers.common import audit, require_admin
from services.api.security import current_user

router = APIRouter()

SECRET_REF_PATTERN = r"^[A-Z][A-Z0-9_]*$"


class OrganizationRequest(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    slug: str = Field(min_length=1, max_length=64, pattern=r"^[a-z0-9][a-z0-9-]*$")
    issuer: str = Field(min_length=1, max_length=500, description="对方令牌的 iss 声明")
    kind: Literal["partner", "external"] = "partner"
    jwks: dict = Field(default_factory=dict, description="对方验签公钥（JWKS）")
    allowed_audiences: list[str] = Field(default_factory=list)


class OrganizationStatusRequest(BaseModel):
    status: Literal["active", "suspended", "revoked"]


class OAuthClientRequest(BaseModel):
    client_id: str = Field(min_length=1, max_length=200)
    token_endpoint: str = Field(min_length=8, max_length=2048)
    scopes: list[str] = Field(default_factory=list)


class CredentialRequest(BaseModel):
    secret_ref: str = Field(min_length=1, max_length=200, pattern=SECRET_REF_PATTERN,
                            description="存放密钥的环境变量名，不是密钥本身")


class RotateRequest(CredentialRequest):
    reason: str = Field(default="", max_length=500)


class AssignOrganizationRequest(BaseModel):
    organization_id: str | None = None


class VerifyTokenRequest(BaseModel):
    token: str = Field(min_length=16)
    audience: str = Field(min_length=1, max_length=500)
    required_scopes: list[str] = Field(default_factory=list)


# --- response models -------------------------------------------------------
# Shapes follow services/a2a/identity.py and services/a2a/registry.py.
# ``extra="allow"`` plus ``response_model_exclude_unset`` keeps the wire format
# exactly as before.


class OrganizationView(BaseModel):
    """One row from ``a2a_organizations`` (JSONB columns parsed)."""

    model_config = ConfigDict(extra="allow")

    id: str
    tenant_id: str
    name: str
    slug: str
    kind: str
    issuer: str
    jwks_json: dict[str, Any]
    allowed_audiences: list[str]
    status: str
    created_by: str | None = None
    created_at: Any = None
    updated_at: Any = None


class OrganizationListResponse(BaseModel):
    model_config = ConfigDict(extra="allow")

    organizations: list[OrganizationView]


class OAuthClientView(BaseModel):
    """Subset returned by ``identity.create_oauth_client``."""

    model_config = ConfigDict(extra="allow")

    id: str
    client_id: str
    token_endpoint: str
    scopes: list[str]
    status: str


class CredentialView(BaseModel):
    """Credential reference returned by store/rotate; ``previous_id`` only on rotate."""

    model_config = ConfigDict(extra="allow")

    id: str
    secret_ref: str
    status: str
    secret_version: int
    previous_id: str | None = None


class CredentialRevoked(BaseModel):
    model_config = ConfigDict(extra="allow")

    id: str
    status: str


class VerifyTokenResponse(BaseModel):
    """Identity resolved from a validated partner access token."""

    model_config = ConfigDict(extra="allow")

    organization_id: str
    organization_slug: str
    issuer: str
    subject: str
    agent_id: str | None = None
    scopes: list[str]
    token_id: str
    expires_at: int


@router.get(
    "/api/a2a/organizations",
    response_model=OrganizationListResponse,
    response_model_exclude_unset=True,
)
def list_organizations(auth=Depends(current_user), db=Depends(get_db)):
    return {"organizations": identity.list_organizations(db, auth["tenant"])}


@router.get(
    "/api/a2a/organizations/{organization_id}",
    response_model=OrganizationView,
    response_model_exclude_unset=True,
)
def get_organization(organization_id: str, auth=Depends(current_user), db=Depends(get_db)):
    organization = identity.get_organization(db, auth["tenant"], organization_id)
    if organization is None:
        raise HTTPException(404, "Organization not found")
    return organization


@router.post(
    "/api/a2a/organizations",
    response_model=OrganizationView,
    response_model_exclude_unset=True,
)
def create_organization(body: OrganizationRequest, auth=Depends(current_user), db=Depends(get_db)):
    """登记合作组织。登记不产生信任，跨组织调用仍需 Trust Center 批准。"""
    require_admin(db, auth)
    organization = identity.create_organization(
        db,
        tenant_id=auth["tenant"],
        name=body.name,
        slug=body.slug,
        issuer=body.issuer,
        kind=body.kind,
        jwks=body.jwks,
        allowed_audiences=body.allowed_audiences,
        created_by=auth["sub"],
    )
    audit(db, auth, "a2a.organization.created", "a2a_organization", organization["id"],
          {"slug": body.slug, "issuer": body.issuer})
    db.commit()
    return organization


@router.post(
    "/api/a2a/organizations/{organization_id}/status",
    response_model=OrganizationView,
    response_model_exclude_unset=True,
)
def set_organization_status(organization_id: str, body: OrganizationStatusRequest,
                            auth=Depends(current_user), db=Depends(get_db)):
    """停用或撤销组织；撤销后该组织的入站令牌立即失效。"""
    require_admin(db, auth)
    if identity.get_organization(db, auth["tenant"], organization_id) is None:
        raise HTTPException(404, "Organization not found")
    identity.set_organization_status(db, auth["tenant"], organization_id, body.status)
    audit(db, auth, "a2a.organization.status_changed", "a2a_organization", organization_id,
          {"status": body.status})
    db.commit()
    return identity.get_organization(db, auth["tenant"], organization_id)


@router.post(
    "/api/a2a/organizations/{organization_id}/oauth-clients",
    response_model=OAuthClientView,
    response_model_exclude_unset=True,
)
def create_oauth_client(organization_id: str, body: OAuthClientRequest,
                        auth=Depends(current_user), db=Depends(get_db)):
    require_admin(db, auth)
    if identity.get_organization(db, auth["tenant"], organization_id) is None:
        raise HTTPException(404, "Organization not found")
    client = identity.create_oauth_client(
        db,
        tenant_id=auth["tenant"],
        organization_id=organization_id,
        client_id=body.client_id,
        token_endpoint=body.token_endpoint,
        scopes=body.scopes,
        created_by=auth["sub"],
    )
    audit(db, auth, "a2a.oauth_client.created", "a2a_oauth_client", client["id"],
          {"organization_id": organization_id, "client_id": body.client_id})
    db.commit()
    return client


@router.post(
    "/api/a2a/oauth-clients/{oauth_client_id}/credentials",
    response_model=CredentialView,
    response_model_exclude_unset=True,
)
def store_credential(oauth_client_id: str, body: CredentialRequest,
                     auth=Depends(current_user), db=Depends(get_db)):
    """登记凭证引用。请求体里只有环境变量名，密钥原文永远不经过 API。"""
    require_admin(db, auth)
    client = db.execute(
        "SELECT id, organization_id FROM a2a_oauth_clients WHERE tenant_id=? AND id=?",
        (auth["tenant"], oauth_client_id),
    ).fetchone()
    if client is None:
        raise HTTPException(404, "OAuth client not found")
    credential = identity.store_credential(
        db,
        tenant_id=auth["tenant"],
        organization_id=client["organization_id"],
        oauth_client_id=oauth_client_id,
        secret_ref=body.secret_ref,
        created_by=auth["sub"],
    )
    audit(db, auth, "a2a.credential.stored", "a2a_credential", credential["id"],
          {"oauth_client_id": oauth_client_id, "secret_ref": body.secret_ref})
    db.commit()
    return credential


@router.post(
    "/api/a2a/credentials/{credential_id}/rotate",
    response_model=CredentialView,
    response_model_exclude_unset=True,
)
def rotate_credential(credential_id: str, body: RotateRequest,
                      auth=Depends(current_user), db=Depends(get_db)):
    require_admin(db, auth)
    try:
        rotated = identity.rotate_credential(
            db,
            tenant_id=auth["tenant"],
            credential_id=credential_id,
            secret_ref=body.secret_ref,
            reason=body.reason,
            rotated_by=auth["sub"],
        )
    except identity.IdentityError as error:
        raise HTTPException(404, str(error)) from error
    audit(db, auth, "a2a.credential.rotated", "a2a_credential", rotated["id"],
          {"previous_id": credential_id, "secret_ref": body.secret_ref, "reason": body.reason})
    db.commit()
    return rotated


@router.post(
    "/api/a2a/credentials/{credential_id}/revoke",
    response_model=CredentialRevoked,
    response_model_exclude_unset=True,
)
def revoke_credential(credential_id: str, auth=Depends(current_user), db=Depends(get_db)):
    require_admin(db, auth)
    identity.revoke_credential(db, auth["tenant"], credential_id)
    audit(db, auth, "a2a.credential.revoked", "a2a_credential", credential_id, {})
    db.commit()
    return {"id": credential_id, "status": "revoked"}


@router.post(
    "/api/a2a/agents/{agent_id}/organization",
    response_model=AgentDetail,
    response_model_exclude_unset=True,
)
def assign_organization(agent_id: str, body: AssignOrganizationRequest,
                        auth=Depends(current_user), db=Depends(get_db)):
    """把已登记的 Agent 归属到合作组织，或解除归属。归属本身不产生信任。"""
    require_admin(db, auth)
    if registry.get_agent(db, auth["tenant"], agent_id) is None:
        raise HTTPException(404, "Agent not found")
    if body.organization_id and identity.get_organization(db, auth["tenant"], body.organization_id) is None:
        raise HTTPException(404, "Organization not found")
    registry.assign_organization(db, auth["tenant"], agent_id, body.organization_id)
    audit(db, auth, "a2a.agent.organization_assigned", "a2a_agent", agent_id,
          {"organization_id": body.organization_id})
    db.commit()
    return registry.get_agent(db, auth["tenant"], agent_id)


@router.post(
    "/api/a2a/organizations/{organization_id}/verify-token",
    response_model=VerifyTokenResponse,
    response_model_exclude_unset=True,
)
def verify_token(organization_id: str, body: VerifyTokenRequest,
                 auth=Depends(current_user), db=Depends(get_db)):
    """校验一枚对方令牌并返回解析出的身份；失败时返回 401 与原因。

    这是诊断入口，不产生任何状态变化。令牌不会被记录到审计里。
    """
    require_admin(db, auth)
    if identity.get_organization(db, auth["tenant"], organization_id) is None:
        raise HTTPException(404, "Organization not found")
    try:
        context = identity.validate_access_token(
            db,
            tenant_id=auth["tenant"],
            token=body.token,
            audience=body.audience,
            required_scopes=tuple(body.required_scopes),
        )
    except identity.IdentityError as error:
        raise HTTPException(401, str(error)) from error
    return {
        "organization_id": context.organization_id,
        "organization_slug": context.organization_slug,
        "issuer": context.issuer,
        "subject": context.subject,
        "agent_id": context.agent_id,
        "scopes": list(context.scopes),
        "token_id": context.token_id,
        "expires_at": context.expires_at,
    }
