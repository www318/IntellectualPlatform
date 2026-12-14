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
import os
import time
from typing import Any, Literal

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


# ---------------------------------------------------------------------------
# Model connection checks and the opt-in single-request inference test.
# ---------------------------------------------------------------------------


class ModelConnectionTestRequest(BaseModel):
    #: ``config`` performs only local checks and never opens a network request.
    mode: Literal["config", "inference"] = "config"


class ModelConnectionTestCheck(BaseModel):
    model_config = ConfigDict(extra="allow")

    key: str
    ok: bool
    detail: str = ""


class ModelConnectionTestResult(BaseModel):
    model_config = ConfigDict(extra="allow")

    ok: bool
    mode: str
    profile_id: str
    provider_id: str = ""
    provider_name: str = ""
    model: str = ""
    checks: list[ModelConnectionTestCheck] = []
    message: str = ""
    reply: str = ""
    latency_ms: int = 0
    prompt_tokens: int = 0
    completion_tokens: int = 0
    #: A real inference test is capped at exactly one request, with no memory
    #: extraction and no retries. These fields make the bound visible to the UI.
    max_requests: int = 0
    memory_extraction: bool = False
    retries: int = 0


def _profile_connection_checks(db, tenant_id: str, profile_id: str):
    row = db.execute(
        "SELECT p.id, p.name, p.model, p.enabled, p.provider_id, "
        "v.name AS provider_name, v.base_url AS provider_base_url, "
        "v.auth_ref AS auth_ref, v.status AS provider_status "
        "FROM model_profiles p JOIN model_providers v "
        "ON v.id=p.provider_id AND v.tenant_id=p.tenant_id "
        "WHERE p.id=? AND p.tenant_id=?",
        (profile_id, tenant_id),
    ).fetchone()
    if not row:
        raise HTTPException(404, "Model profile not found")
    base_url = str(row["provider_base_url"] or "").strip() or os.getenv("IPX_CHAT_BASE_URL", "").strip()
    auth_ref = str(row["auth_ref"] or "").strip()
    credential_ok = not auth_ref or bool(os.getenv(auth_ref, "").strip())
    checks = [
        ModelConnectionTestCheck(
            key="profile",
            ok=bool(row["enabled"]),
            detail="Profile 已启用" if row["enabled"] else "Profile 已停用",
        ),
        ModelConnectionTestCheck(
            key="provider",
            ok=str(row["provider_status"] or "") == "active",
            detail="供应商启用" if str(row["provider_status"] or "") == "active" else "供应商已停用",
        ),
        ModelConnectionTestCheck(
            key="model",
            ok=bool(str(row["model"] or "").strip()),
            detail=str(row["model"] or "未填写模型名"),
        ),
        ModelConnectionTestCheck(
            key="endpoint",
            ok=bool(base_url),
            detail=base_url or "未配置服务地址（且无平台默认地址）",
        ),
        ModelConnectionTestCheck(
            key="credential",
            ok=credential_ok,
            detail="未配置凭证引用" if not auth_ref else (
                f"凭证 {auth_ref} 已配置" if credential_ok else f"凭证 {auth_ref} 对应环境变量为空"
            ),
        ),
    ]
    return row, checks, base_url


@router.post(
    "/api/model-profiles/{profile_id}/test-connection",
    response_model=ModelConnectionTestResult,
    response_model_exclude_unset=True,
)
def test_model_profile_connection(
    profile_id: str,
    body: ModelConnectionTestRequest,
    auth=Depends(current_user),
    db=Depends(get_db),
):
    """Check a model configuration; optionally send exactly one inference request.

    Configuration mode is local-only. Inference mode never retries, never uses a
    fallback provider and never schedules memory extraction: one click = at most
    one outbound request. A failure after dispatch is reported as a consumed
    attempt rather than retried.
    """
    require_admin(db, auth)
    row, checks, _base_url = _profile_connection_checks(db, auth["tenant"], profile_id)
    checks_ok = all(check.ok for check in checks)
    base = {
        "ok": checks_ok,
        "mode": body.mode,
        "profile_id": profile_id,
        "provider_id": str(row["provider_id"] or ""),
        "provider_name": str(row["provider_name"] or ""),
        "model": str(row["model"] or ""),
        "checks": checks,
    }
    if body.mode == "config":
        return {
            **base,
            "message": "配置检查通过；未发送推理请求。" if checks_ok else "配置检查未通过；未发送推理请求。",
        }
    if not checks_ok:
        return {**base, "ok": False, "message": "配置不可用，未发送推理请求。", "max_requests": 1}

    from services.model_gateway.client import profile_client

    # The single-profile client is intentional: no FallbackChatClient and
    # max_retries=0. There is no memory/planner step in this endpoint at all.
    client = profile_client(db, auth["tenant"], profile_id, timeout=15.0, max_retries=0)
    if client is None:
        return {**base, "ok": False, "message": "配置不完整，未发送推理请求。", "max_requests": 1}
    started = time.monotonic()
    try:
        result = client.complete(
            [{"role": "user", "content": "只回复：OK"}],
            temperature=0.0,
            max_tokens=8,
        )
    except Exception as error:  # noqa: BLE001 - shown to the operator as a test result
        elapsed = int((time.monotonic() - started) * 1000)
        return {
            **base,
            "ok": False,
            "mode": "inference",
            "message": f"真实推理失败：已调用 1 次（不重试，可能已计费）。{type(error).__name__}: {str(error)[:300]}",
            "latency_ms": elapsed,
            "max_requests": 1,
            "memory_extraction": False,
            "retries": 0,
        }
    latency_ms = int(getattr(result, "latency_ms", 0) or int((time.monotonic() - started) * 1000))
    try:
        audit(db, auth, "model_profile.test_connection", "model_profile", profile_id,
              {"mode": "inference", "model": str(row["model"] or "")})
        db.commit()
    except Exception:
        db.rollback()
    return {
        **base,
        "ok": True,
        "mode": "inference",
        "message": "已调用 1 次，记忆提取已跳过（真实测试不启用记忆与重试）。",
        "reply": str(result.text or "")[:500],
        "latency_ms": latency_ms,
        "prompt_tokens": int(getattr(result, "prompt_tokens", 0) or 0),
        "completion_tokens": int(getattr(result, "completion_tokens", 0) or 0),
        "max_requests": 1,
        "memory_extraction": False,
        "retries": 0,
    }
