"""Authentication, tenant profile and administrator audit routes.

Credentials are owned by the identity service: registration and login are
forwarded to it, and this module only seeds the tenant's Python-side defaults.
The routes keep the browser's snake_case contract.
"""
from __future__ import annotations

import logging
import uuid

from fastapi import APIRouter, Depends, HTTPException

from services.api import identity
from services.api.database import get_db, seed_agent_platform, set_tenant_context
from services.api.routers.common import audit, require_admin, user_row
from services.api.routers.models import LoginRequest, OrganizationRequest, RegisterRequest
from services.api.security import current_user

logger = logging.getLogger("ipx.api.auth")

router = APIRouter()


def _forward(call):
    try:
        return call()
    except identity.IdentityError as error:
        raise HTTPException(error.status_code, error.detail) from None


@router.post("/api/auth/register", status_code=201)
def register(body: RegisterRequest, db=Depends(get_db)):
    session = _forward(lambda: identity.register(body.tenant_name, body.name, body.email, body.password))
    tenant_id, user_id = session["user"]["tenant_id"], session["user"]["id"]
    try:
        # The account already exists in the identity service; a missing default
        # agent is recoverable, so it must not turn a successful signup into an
        # error response.
        set_tenant_context(db, tenant_id)
        seed_agent_platform(db, tenant_id, user_id)
        db.commit()
    except Exception as error:  # noqa: BLE001 - bootstrap is best effort
        db.rollback()
        logger.warning("could not seed default agent platform for tenant %s: %s", tenant_id, error)
    return session


@router.post("/api/auth/login")
def login(body: LoginRequest):
    if not body.tenant_slug:
        raise HTTPException(422, "tenant_slug is required")
    return _forward(lambda: identity.login(body.tenant_slug, body.email, body.password))


@router.get("/api/auth/me")
def me(auth=Depends(current_user), db=Depends(get_db)):
    user = user_row(db, auth["sub"])
    user["roles"] = [row[0] for row in db.execute(
        "SELECT r.name FROM user_roles ur JOIN roles r ON r.id=ur.role_id WHERE ur.user_id=? AND r.tenant_id=?",
        (auth["sub"], auth["tenant"]),
    ).fetchall()]
    return user


@router.get("/api/organizations")
def list_organizations(auth=Depends(current_user), db=Depends(get_db)):
    return [dict(row) for row in db.execute(
        "SELECT o.*, COUNT(d.id) AS department_count FROM organizations o "
        "LEFT JOIN departments d ON d.organization_id=o.id WHERE o.tenant_id=? "
        "GROUP BY o.id ORDER BY o.created_at", (auth["tenant"],)
    ).fetchall()]


@router.post("/api/organizations", status_code=201)
def create_organization(body: OrganizationRequest, auth=Depends(current_user), db=Depends(get_db)):
    require_admin(db, auth)
    org_id = str(uuid.uuid4())
    try:
        db.execute("INSERT INTO organizations(id,tenant_id,name) VALUES(?,?,?)", (org_id, auth["tenant"], body.name))
        audit(db, auth, "create", "organization", org_id, {"name": body.name})
        db.commit()
    except Exception as exc:
        db.rollback()
        raise HTTPException(409, "Organization name already exists") from exc
    return {"id": org_id, "name": body.name}


@router.get("/api/audit-logs")
def list_audit_logs(limit: int = 100, auth=Depends(current_user), db=Depends(get_db)):
    require_admin(db, auth)
    limit = max(1, min(limit, 500))
    return [dict(row) for row in db.execute(
        "SELECT id,user_id,action,resource_type,resource_id,details,created_at FROM audit_logs "
        "WHERE tenant_id=? ORDER BY created_at DESC LIMIT ?", (auth["tenant"], limit)
    ).fetchall()]
