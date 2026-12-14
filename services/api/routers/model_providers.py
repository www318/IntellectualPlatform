"""Model provider and profile management beyond the registry baseline.

`harnesses.py` already owns the read/create routes; this module adds the
missing lifecycle operations used by the Desktop 模型服务 page:

* update/delete a provider (deleting cascades its profiles);
* add a profile under a provider, update or delete a profile.

Credentials are references only (environment or secret-manager names), never
values: ``auth_ref`` is validated as an uppercase environment variable name and
the API never returns a secret.
"""
from __future__ import annotations

import re
import uuid
from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict, Field, field_validator

from services.api.database import get_db, is_integrity_error
from services.api.routers.common import audit, require_admin
from services.api.security import current_user

router = APIRouter()

AUTH_REF = re.compile(r"^[A-Z][A-Z0-9_]{2,80}$")


class ModelProviderView(BaseModel):
    """One ``model_providers`` row as built by ``_provider(row)``."""

    model_config = ConfigDict(extra="allow")

    id: str
    name: str
    kind: str
    base_url: str | None = None
    auth_ref: str | None = None
    status: str
    created_at: Any = None
    updated_at: Any = None


class ModelProfileView(BaseModel):
    """One ``model_profiles`` row as built by ``_profile(row)``."""

    model_config = ConfigDict(extra="allow")

    id: str
    provider_id: str
    provider_name: str | None = None
    name: str
    model: str
    params: dict[str, Any] = {}
    context_window: int = 0
    enabled: bool = True
    created_at: Any = None
    updated_at: Any = None


class ProviderUpdateRequest(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=120)
    kind: str | None = Field(default=None, min_length=2, max_length=32)
    base_url: str | None = Field(default=None, max_length=1024)
    auth_ref: str | None = Field(default=None, max_length=200)
    status: str | None = Field(default=None)

    @field_validator("status")
    @classmethod
    def _status(cls, value: str | None) -> str | None:
        if value is not None and value not in {"active", "disabled"}:
            raise ValueError("status must be active or disabled")
        return value

    @field_validator("auth_ref")
    @classmethod
    def _auth_ref(cls, value: str | None) -> str | None:
        if value is None:
            return None
        value = value.strip()
        if value and not AUTH_REF.fullmatch(value):
            raise ValueError("auth_ref must be an environment variable name such as OPENAI_API_KEY")
        return value

    @field_validator("base_url")
    @classmethod
    def _url(cls, value: str | None) -> str | None:
        if value is None:
            return None
        value = value.strip()
        if value and not value.startswith(("http://", "https://")):
            raise ValueError("base_url must start with http:// or https://")
        return value.rstrip("/")

    @field_validator("kind")
    @classmethod
    def _kind(cls, value: str | None) -> str | None:
        if value is not None and not re.fullmatch(r"[a-z][a-z0-9-]{1,31}", value):
            raise ValueError("kind must be lowercase letters, digits or '-'")
        return value


class ProfileCreateRequest(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    model: str = Field(min_length=1, max_length=160)
    params: dict = Field(default_factory=dict)
    context_window: int = Field(default=0, ge=0, le=10_000_000)
    enabled: bool = True

    @field_validator("model")
    @classmethod
    def _model(cls, value: str) -> str:
        return _model_id(value)


class ProfileUpdateRequest(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=120)
    model: str | None = Field(default=None, min_length=1, max_length=160)
    params: dict | None = None
    context_window: int | None = Field(default=None, ge=0, le=10_000_000)
    enabled: bool | None = None

    @field_validator("model")
    @classmethod
    def _model(cls, value: str | None) -> str | None:
        return None if value is None else _model_id(value)


def _model_id(value: str) -> str:
    value = value.strip()
    if re.search(r"\s", value):
        raise ValueError(
            "model must be the provider's API model id (for example deepseek-flash), "
            "not a display name"
        )
    return value


def _provider(row) -> dict:
    return {
        "id": str(row["id"]),
        "name": row["name"],
        "kind": row["kind"],
        "base_url": row["base_url"],
        "auth_ref": row["auth_ref"],
        "status": row["status"],
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
    }


def _profile(row) -> dict:
    return {
        "id": str(row["id"]),
        "provider_id": str(row["provider_id"]),
        "provider_name": row["provider_name"],
        "name": row["name"],
        "model": row["model"],
        "params": row["params_json"] if isinstance(row["params_json"], dict) else {},
        "context_window": int(row["context_window"] or 0),
        "enabled": bool(row["enabled"]),
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
    }


def _owned_provider(db, tenant_id: str, provider_id: str):
    row = db.execute(
        "SELECT * FROM model_providers WHERE id=? AND tenant_id=?",
        (provider_id, tenant_id),
    ).fetchone()
    if not row:
        raise HTTPException(404, "Model provider not found")
    return row


def _owned_profile(db, tenant_id: str, profile_id: str):
    row = db.execute(
        "SELECT p.*,v.name AS provider_name FROM model_profiles p "
        "JOIN model_providers v ON v.id=p.provider_id AND v.tenant_id=p.tenant_id "
        "WHERE p.id=? AND p.tenant_id=?",
        (profile_id, tenant_id),
    ).fetchone()
    if not row:
        raise HTTPException(404, "Model profile not found")
    return row


@router.patch("/api/model-providers/{provider_id}", response_model=ModelProviderView, response_model_exclude_unset=True)
def update_provider(
    provider_id: str,
    body: ProviderUpdateRequest,
    auth=Depends(current_user),
    db=Depends(get_db),
):
    require_admin(db, auth)
    _owned_provider(db, auth["tenant"], provider_id)
    provided = body.model_dump(exclude_unset=True)
    assignments, values = [], []
    for field in ("name", "kind", "base_url", "auth_ref", "status"):
        if field in provided and provided[field] is not None:
            assignments.append(f"{field}=?")
            values.append(provided[field].strip() if field == "name" else provided[field])
    try:
        if assignments:
            values.extend([provider_id, auth["tenant"]])
            db.execute(
                "UPDATE model_providers SET " + ", ".join(assignments) + ", updated_at=now() "
                "WHERE id=? AND tenant_id=?",
                tuple(values),
            )
    except Exception as error:
        db.rollback()
        if is_integrity_error(error):
            raise HTTPException(409, "A provider with this name already exists") from None
        raise
    audit(db, auth, "model_provider.update", "model_provider", provider_id, {"fields": sorted(provided)})
    db.commit()
    return _provider(_owned_provider(db, auth["tenant"], provider_id))


@router.delete("/api/model-providers/{provider_id}", status_code=204)
def delete_provider(provider_id: str, auth=Depends(current_user), db=Depends(get_db)):
    require_admin(db, auth)
    _owned_provider(db, auth["tenant"], provider_id)
    db.execute(
        "DELETE FROM model_providers WHERE id=? AND tenant_id=?",
        (provider_id, auth["tenant"]),
    )
    audit(db, auth, "model_provider.delete", "model_provider", provider_id, {})
    db.commit()
    return None


@router.post("/api/model-providers/{provider_id}/profiles", status_code=201, response_model=ModelProfileView, response_model_exclude_unset=True)
def create_provider_profile(
    provider_id: str,
    body: ProfileCreateRequest,
    auth=Depends(current_user),
    db=Depends(get_db),
):
    require_admin(db, auth)
    _owned_provider(db, auth["tenant"], provider_id)
    profile_id = str(uuid.uuid4())
    try:
        db.execute(
            "INSERT INTO model_profiles"
            "(id,tenant_id,provider_id,name,model,params_json,context_window,enabled) "
            "VALUES(?,?,?,?,?,?,?,?)",
            (
                profile_id, auth["tenant"], provider_id, body.name.strip(),
                body.model.strip(), body.params, body.context_window, body.enabled,
            ),
        )
    except Exception as error:
        db.rollback()
        if is_integrity_error(error):
            raise HTTPException(409, "A model profile with this name already exists") from None
        raise
    audit(db, auth, "model_profile.create", "model_profile", profile_id, {"model": body.model})
    db.commit()
    return _profile(_owned_profile(db, auth["tenant"], profile_id))


@router.patch("/api/model-profiles/{profile_id}", response_model=ModelProfileView, response_model_exclude_unset=True)
def update_profile(
    profile_id: str,
    body: ProfileUpdateRequest,
    auth=Depends(current_user),
    db=Depends(get_db),
):
    require_admin(db, auth)
    _owned_profile(db, auth["tenant"], profile_id)
    provided = body.model_dump(exclude_unset=True)
    assignments, values = [], []
    for field in ("name", "model", "context_window", "enabled"):
        if field in provided and provided[field] is not None:
            assignments.append(f"{field}=?")
            values.append(provided[field])
    if "params" in provided and provided["params"] is not None:
        assignments.append("params_json=?")
        values.append(provided["params"])
    try:
        if assignments:
            values.extend([profile_id, auth["tenant"]])
            db.execute(
                "UPDATE model_profiles SET " + ", ".join(assignments) + ", updated_at=now() "
                "WHERE id=? AND tenant_id=?",
                tuple(values),
            )
    except Exception as error:
        db.rollback()
        if is_integrity_error(error):
            raise HTTPException(409, "A model profile with this name already exists") from None
        raise
    audit(db, auth, "model_profile.update", "model_profile", profile_id, {"fields": sorted(provided)})
    db.commit()
    return _profile(_owned_profile(db, auth["tenant"], profile_id))


@router.delete("/api/model-profiles/{profile_id}", status_code=204)
def delete_profile(profile_id: str, auth=Depends(current_user), db=Depends(get_db)):
    require_admin(db, auth)
    _owned_profile(db, auth["tenant"], profile_id)
    db.execute(
        "DELETE FROM model_profiles WHERE id=? AND tenant_id=?",
        (profile_id, auth["tenant"]),
    )
    audit(db, auth, "model_profile.delete", "model_profile", profile_id, {})
    db.commit()
    return None
