"""Authentication, tenant profile and administrator audit routes.

Credentials are owned by the identity service: registration and login are
forwarded to it, and this module only seeds the tenant's Python-side defaults.
The routes keep the browser's snake_case contract.
"""
from __future__ import annotations

import logging
import io
import uuid

from typing import Any

from fastapi import APIRouter, Depends, File, HTTPException, Query, Request, Response, UploadFile
from PIL import Image, ImageOps, UnidentifiedImageError
from pydantic import BaseModel, ConfigDict
from starlette.concurrency import run_in_threadpool

from services.api import identity, object_storage
from services.api.database import get_db, seed_agent_platform, set_tenant_context
from services.api.routers.common import audit, require_admin, user_row
from services.api.routers.models import (
    LoginRequest,
    LogoutRequest,
    OrganizationRequest,
    PairingRedeemRequest,
    ProfileUpdateRequest,
    RefreshRequest,
    RegisterRequest,
)
from services.api.security import current_user

logger = logging.getLogger("ipx.api.auth")

router = APIRouter()
MAX_AVATAR_BYTES = 2 * 1024 * 1024


# --- response models -------------------------------------------------------
# See services/api/routers/runs.py for the convention: ``extra="allow"`` plus
# ``response_model_exclude_unset=True`` keeps the wire format unchanged while
# publishing a named schema. Timestamps stay ``Any`` (datetime or ISO string),
# and jsonb columns are loaded as JSON text, so ``details`` is ``Any`` too.


class AuthUser(BaseModel):
    model_config = ConfigDict(extra="allow")

    id: str | None = None
    tenant_id: str | None = None
    email: str | None = None
    name: str | None = None


class AuthSession(BaseModel):
    model_config = ConfigDict(extra="allow")

    access_token: str
    refresh_token: str
    token_type: str
    expires_in: int | None = None
    user: AuthUser
    tenant_slug: str | None = None


class PairingCode(BaseModel):
    model_config = ConfigDict(extra="allow")

    code: str
    expires_at: Any = None
    expires_in: int | None = None


class UserProfile(BaseModel):
    model_config = ConfigDict(extra="allow")

    id: str
    tenant_id: str
    email: str
    display_name: str
    bio: str | None = None
    profile_updated_at: Any = None
    avatar_url: str | None = None
    roles: list[str] = []


class Organization(BaseModel):
    model_config = ConfigDict(extra="allow")

    id: str
    tenant_id: str
    name: str
    created_at: Any = None
    department_count: int | None = None


class OrganizationCreated(BaseModel):
    model_config = ConfigDict(extra="allow")

    id: str
    name: str


class Department(BaseModel):
    model_config = ConfigDict(extra="allow")

    id: str
    name: str
    organization_id: str


class TenantUser(BaseModel):
    model_config = ConfigDict(extra="allow")

    id: str
    email: str
    display_name: str


class AuditLog(BaseModel):
    model_config = ConfigDict(extra="allow")

    id: str
    user_id: str | None = None
    action: str
    resource_type: str
    resource_id: str
    details: Any = None
    created_at: Any = None


def _forward(call):
    try:
        return call()
    except identity.IdentityError as error:
        raise HTTPException(error.status_code, error.detail) from None


@router.post("/api/auth/register", status_code=201, response_model=AuthSession, response_model_exclude_unset=True)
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


@router.post("/api/auth/login", response_model=AuthSession, response_model_exclude_unset=True)
def login(body: LoginRequest):
    if not body.tenant_slug:
        raise HTTPException(422, "tenant_slug is required")
    return _forward(lambda: identity.login(body.tenant_slug, body.email, body.password))


@router.post("/api/auth/refresh", response_model=AuthSession, response_model_exclude_unset=True)
def refresh(body: RefreshRequest):
    return _forward(lambda: identity.refresh(body.refresh_token))


@router.post("/api/auth/logout", status_code=204)
def logout(request: Request, body: LogoutRequest | None = None, auth=Depends(current_user)):
    """吊销当前 refresh token；本地状态由客户端清理。"""
    header = request.headers.get("authorization", "")
    token = header[7:].strip() if header.lower().startswith("bearer ") else ""
    _forward(lambda: identity.logout(token, body.refresh_token if body else None))
    return Response(status_code=204)


@router.post("/api/auth/pairing-codes", response_model=PairingCode, response_model_exclude_unset=True)
def create_pairing_code(request: Request, auth=Depends(current_user)):
    """已登录的桌面端生成一次性手机配对码。"""
    header = request.headers.get("authorization", "")
    token = header[7:].strip() if header.lower().startswith("bearer ") else ""
    return _forward(lambda: identity.create_pairing_code(token))


@router.post("/api/auth/pairing-codes/redeem", response_model=AuthSession, response_model_exclude_unset=True)
def redeem_pairing_code(body: PairingRedeemRequest):
    """手机扫码后凭配对码换取令牌；接口匿名，码本身即凭证。"""
    return _forward(lambda: identity.redeem_pairing_code(body.code))


def _profile(db, auth):
    user = user_row(db, auth["sub"])
    avatar_key = user.pop("avatar_key")
    user.pop("avatar_media_type")
    user["avatar_url"] = object_storage.presign_get(avatar_key, "avatar", expires=3600, inline=True) if avatar_key else None
    user["roles"] = [row[0] for row in db.execute(
        "SELECT r.name FROM user_roles ur JOIN roles r ON r.id=ur.role_id WHERE ur.user_id=? AND r.tenant_id=?",
        (auth["sub"], auth["tenant"]),
    ).fetchall()]
    return user


@router.get("/api/auth/me", response_model=UserProfile, response_model_exclude_unset=True)
def me(auth=Depends(current_user), db=Depends(get_db)):
    return _profile(db, auth)


@router.patch("/api/auth/me", response_model=UserProfile, response_model_exclude_unset=True)
def update_profile(body: ProfileUpdateRequest, auth=Depends(current_user), db=Depends(get_db)):
    if not body.model_fields_set:
        raise HTTPException(422, "No profile fields were provided")
    user_row(db, auth["sub"])
    db.execute(
        "UPDATE users SET display_name=COALESCE(?,display_name),bio=COALESCE(?,bio),profile_updated_at=now() "
        "WHERE tenant_id=? AND id=? AND status='active'",
        (body.display_name, body.bio, auth["tenant"], auth["sub"]),
    )
    audit(db, auth, "profile.update", "user", auth["sub"])
    db.commit()
    return _profile(db, auth)


def _prepare_avatar(data: bytes, declared_type: str | None) -> bytes:
    formats = {"PNG": "image/png", "JPEG": "image/jpeg", "WEBP": "image/webp"}
    try:
        with Image.open(io.BytesIO(data)) as source:
            if formats.get(source.format or "") != declared_type or source.width * source.height > 16_000_000:
                raise ValueError("Unsupported avatar format or dimensions")
            image = ImageOps.exif_transpose(source)
            image.thumbnail((512, 512))
            image = image.convert("RGBA" if "A" in image.getbands() else "RGB")
            output = io.BytesIO()
            image.save(output, format="WEBP", quality=85, method=4)
            return output.getvalue()
    except (UnidentifiedImageError, OSError, ValueError, Image.DecompressionBombError) as error:
        raise HTTPException(415, "Avatar must be a valid PNG, JPEG or WebP image") from error


@router.post("/api/auth/me/avatar", response_model=UserProfile, response_model_exclude_unset=True)
async def upload_avatar(file: UploadFile = File(...), auth=Depends(current_user), db=Depends(get_db)):
    user = user_row(db, auth["sub"])
    data = await file.read(MAX_AVATAR_BYTES + 1)
    await file.close()
    if len(data) > MAX_AVATAR_BYTES:
        raise HTTPException(413, "Avatar exceeds the 2 MB limit")

    def _store() -> dict:
        """图像处理、对象存储与写库的同步段。"""
        prepared = _prepare_avatar(data, file.content_type)
        media_type = "image/webp"
        key = f"{auth['tenant']}/avatars/{auth['sub']}/{uuid.uuid4().hex}.webp"
        try:
            object_storage.ensure_bucket()
            object_storage.internal_client().put_object(
                Bucket=object_storage.bucket_name(), Key=key, Body=prepared, ContentType=media_type,
            )
        except Exception as error:
            raise HTTPException(503, "Avatar storage is unavailable") from error
        try:
            db.execute(
                "UPDATE users SET avatar_key=?,avatar_media_type=?,profile_updated_at=now() "
                "WHERE tenant_id=? AND id=? AND status='active'",
                (key, media_type, auth["tenant"], auth["sub"]),
            )
            audit(db, auth, "profile.avatar.update", "user", auth["sub"])
            db.commit()
        except Exception:
            db.rollback()
            object_storage.delete_object(key)
            raise
        if user["avatar_key"]:
            try:
                object_storage.delete_object(user["avatar_key"])
            except Exception:
                logger.warning("could not remove old avatar for user %s", auth["sub"])
        return _profile(db, auth)

    return await run_in_threadpool(_store)


@router.delete("/api/auth/me/avatar", response_model=UserProfile, response_model_exclude_unset=True)
def delete_avatar(auth=Depends(current_user), db=Depends(get_db)):
    user = user_row(db, auth["sub"])
    if not user["avatar_key"]:
        return _profile(db, auth)
    db.execute(
        "UPDATE users SET avatar_key=NULL,avatar_media_type=NULL,profile_updated_at=now() "
        "WHERE tenant_id=? AND id=?", (auth["tenant"], auth["sub"]),
    )
    audit(db, auth, "profile.avatar.delete", "user", auth["sub"])
    db.commit()
    try:
        object_storage.delete_object(user["avatar_key"])
    except Exception:
        logger.warning("could not remove avatar object for user %s", auth["sub"])
    return _profile(db, auth)


@router.get("/api/organizations", response_model=list[Organization], response_model_exclude_unset=True)
def list_organizations(auth=Depends(current_user), db=Depends(get_db)):
    return [dict(row) for row in db.execute(
        "SELECT o.*, COUNT(d.id) AS department_count FROM organizations o "
        "LEFT JOIN departments d ON d.organization_id=o.id WHERE o.tenant_id=? "
        "GROUP BY o.id ORDER BY o.created_at", (auth["tenant"],)
    ).fetchall()]


@router.get("/api/departments", response_model=list[Department], response_model_exclude_unset=True)
def list_departments(auth=Depends(current_user), db=Depends(get_db)):
    """Departments available as skill visibility targets."""
    rows = db.execute(
        "SELECT id,name,organization_id FROM departments WHERE tenant_id=? ORDER BY name",
        (auth["tenant"],),
    ).fetchall()
    return [
        {"id": str(row["id"]), "name": row["name"], "organization_id": str(row["organization_id"])}
        for row in rows
    ]


@router.get("/api/users", response_model=list[TenantUser], response_model_exclude_unset=True)
def list_tenant_users(auth=Depends(current_user), db=Depends(get_db)):
    """Admin-only identity choices for document visibility controls."""
    require_admin(db, auth)
    rows = db.execute(
        "SELECT id,email,display_name FROM users WHERE tenant_id=? AND status='active' ORDER BY display_name,email",
        (auth["tenant"],),
    ).fetchall()
    return [dict(row) for row in rows]


@router.post("/api/organizations", status_code=201, response_model=OrganizationCreated, response_model_exclude_unset=True)
def create_organization(body: OrganizationRequest, auth=Depends(current_user), db=Depends(get_db)):
    require_admin(db, auth)
    org_id = str(uuid.uuid4())
    try:
        db.execute("INSERT INTO organizations(id,tenant_id,name) VALUES(?,?,?)", (org_id, auth["tenant"], body.name))
        audit(db, auth, "create", "organization", org_id, {"name": body.name})
        db.commit()
    except Exception as exc:
        db.rollback()
        sqlstate = getattr(exc, "sqlstate", None)
        message = str(exc).lower()
        if sqlstate == "23505" or "unique" in message or "duplicate key" in message:
            raise HTTPException(409, "Organization name already exists") from exc
        logger.exception("create_organization failed")
        raise HTTPException(500, "Could not create organization") from exc
    return {"id": org_id, "name": body.name}


@router.get("/api/audit-logs", response_model=list[AuditLog], response_model_exclude_unset=True)
def list_audit_logs(limit: int = 100, offset: int = Query(default=0, ge=0), auth=Depends(current_user), db=Depends(get_db)):
    require_admin(db, auth)
    limit = max(1, min(limit, 500))
    return [dict(row) for row in db.execute(
        "SELECT id,user_id,action,resource_type,resource_id,details,created_at FROM audit_logs "
        "WHERE tenant_id=? ORDER BY created_at DESC, id DESC LIMIT ? OFFSET ?", (auth["tenant"], limit, offset)
    ).fetchall()]
