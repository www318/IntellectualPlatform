"""Authentication, tenant profile and administrator audit routes."""
from __future__ import annotations

import re
import uuid

from fastapi import APIRouter, Depends, HTTPException

from services.api.database import get_db, is_postgres, seed_agent_platform, set_tenant_context
from services.api.routers.common import audit, require_admin, user_row
from services.api.routers.models import LoginRequest, OrganizationRequest, RegisterRequest
from services.api.security import current_user, hash_password, issue_token, verify_password

router = APIRouter()


@router.post("/api/auth/register", status_code=201)
def register(body: RegisterRequest, db=Depends(get_db)):
    email = body.email.lower().strip()
    slug = re.sub(r"[^a-z0-9]+", "-", body.tenant_name.lower()).strip("-")[:80] or str(uuid.uuid4())
    tenant_id, user_id = str(uuid.uuid4()), str(uuid.uuid4())
    try:
        db.execute("INSERT INTO tenants(id,name,slug) VALUES(?,?,?)", (tenant_id, body.tenant_name, f"{slug}-{tenant_id[:8]}"))
        set_tenant_context(db, tenant_id)
        db.execute(
            "INSERT INTO users(id,tenant_id,email,display_name,password_hash) VALUES(?,?,?,?,?)",
            (user_id, tenant_id, email, body.name, hash_password(body.password)),
        )
        role_id = str(uuid.uuid4())
        db.execute("INSERT INTO roles(id,tenant_id,name) VALUES(?,?,'admin')", (role_id, tenant_id))
        db.execute("INSERT INTO user_roles(tenant_id,user_id,role_id) VALUES(?,?,?)", (tenant_id, user_id, role_id))
        seed_agent_platform(db, tenant_id, user_id)
        db.execute(
            "INSERT INTO audit_logs(id,tenant_id,user_id,action,resource_type,resource_id) VALUES(?,?,?,'register','tenant',?)",
            (str(uuid.uuid4()), tenant_id, user_id, tenant_id),
        )
        db.commit()
    except Exception as exc:
        db.rollback()
        raise HTTPException(409, "Could not create account") from exc
    return {"access_token": issue_token(user_id, tenant_id), "token_type": "bearer", "tenant_slug": f"{slug}-{tenant_id[:8]}", "user": {"id": user_id, "tenant_id": tenant_id, "email": email, "name": body.name}}


@router.post("/api/auth/login")
def login(body: LoginRequest, db=Depends(get_db)):
    if is_postgres() and not body.tenant_slug:
        raise HTTPException(422, "tenant_slug is required for PostgreSQL tenant-scoped login")
    if body.tenant_slug:
        tenant = db.execute("SELECT id FROM tenants WHERE slug=? AND status='active'", (body.tenant_slug.lower().strip(),)).fetchone()
        if not tenant:
            raise HTTPException(401, "Email or password is incorrect")
        tenant_id = tenant["id"]
        set_tenant_context(db, tenant_id)
        row = db.execute("SELECT * FROM users WHERE tenant_id=? AND email=?", (tenant_id, body.email.lower().strip())).fetchone()
    else:
        row = db.execute("SELECT * FROM users WHERE email=?", (body.email.lower().strip(),)).fetchone()
    if not row or not verify_password(body.password, row["password_hash"]):
        raise HTTPException(401, "Email or password is incorrect")
    return {"access_token": issue_token(row["id"], row["tenant_id"]), "token_type": "bearer", "user": {"id": row["id"], "tenant_id": row["tenant_id"], "email": row["email"], "name": row["display_name"]}}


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
