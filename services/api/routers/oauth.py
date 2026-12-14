"""OAuth 连接管理 API。

授权 URL 由管理员获取；回调是公开地址（飞书/GitHub 重定向回来），但 state 带
HMAC 签名并绑定租户与连接，因此不需要管理员令牌就能完成换票。
"""
from __future__ import annotations

from typing import Any
from urllib.parse import urlparse

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import HTMLResponse
from pydantic import BaseModel, ConfigDict

from packages.connector_hub.oauth import OAuthError
from services.api.database import get_db
from services.api.routers.common import audit, require_admin
from services.api.routers.models import OAuthConnectionCreateRequest
from services.api.security import current_user
from services.connector_hub import oauth_service

router = APIRouter()


class OAuthConnectionView(BaseModel):
    """One OAuth connection from ``oauth_service._public(row)``."""

    model_config = ConfigDict(extra="allow")

    id: str
    provider: str
    name: str
    client_id_env: str
    client_secret_env: str
    scopes: str = ""
    status: str
    expires_at: Any = None
    last_error: str | None = None
    created_at: Any = None
    updated_at: Any = None


class OAuthAuthorizeUrlView(BaseModel):
    """Response of ``begin_authorization``."""

    model_config = ConfigDict(extra="allow")

    authorize_url: str
    state: str


@router.get("/api/oauth/connections", response_model=list[OAuthConnectionView], response_model_exclude_unset=True)
def list_oauth_connections(auth=Depends(current_user), db=Depends(get_db)):
    require_admin(db, auth)
    return oauth_service.list_connections(db, auth["tenant"])


@router.post("/api/oauth/connections", status_code=201, response_model=OAuthConnectionView, response_model_exclude_unset=True)
def create_oauth_connection(body: OAuthConnectionCreateRequest, auth=Depends(current_user), db=Depends(get_db)):
    require_admin(db, auth)
    try:
        connection = oauth_service.create_connection(
            db, auth["tenant"], auth["sub"],
            provider_name=body.provider, name=body.name,
            client_id_env=body.client_id_env, client_secret_env=body.client_secret_env,
            scopes=body.scopes,
        )
    except (OAuthError, ValueError) as error:
        raise HTTPException(422, str(error)) from error
    audit(db, auth, "oauth.connection.create", "oauth_connection", connection["id"], {"provider": body.provider})
    db.commit()
    return connection


@router.delete("/api/oauth/connections/{connection_id}", status_code=204)
def delete_oauth_connection(connection_id: str, auth=Depends(current_user), db=Depends(get_db)):
    require_admin(db, auth)
    if not oauth_service.delete_connection(db, auth["tenant"], connection_id):
        raise HTTPException(404, "OAuth connection not found")
    audit(db, auth, "oauth.connection.delete", "oauth_connection", connection_id)
    db.commit()


@router.get("/api/oauth/connections/{connection_id}/authorize-url", response_model=OAuthAuthorizeUrlView, response_model_exclude_unset=True)
def oauth_authorize_url(connection_id: str, redirect_uri: str, auth=Depends(current_user), db=Depends(get_db)):
    require_admin(db, auth)
    parsed = urlparse(redirect_uri)
    if parsed.scheme not in {"http", "https"} or not parsed.netloc:
        raise HTTPException(422, "redirect_uri must be an absolute http(s) URL")
    try:
        result = oauth_service.begin_authorization(db, auth["tenant"], connection_id, redirect_uri)
    except ValueError as error:
        raise HTTPException(404, str(error)) from error
    except OAuthError as error:
        raise HTTPException(422, str(error)) from error
    audit(db, auth, "oauth.connection.authorize", "oauth_connection", connection_id)
    db.commit()
    return result


@router.post("/api/oauth/connections/{connection_id}/refresh", response_model=OAuthConnectionView, response_model_exclude_unset=True)
def refresh_oauth_connection(connection_id: str, auth=Depends(current_user), db=Depends(get_db)):
    require_admin(db, auth)
    try:
        connection = oauth_service.refresh_connection(db, auth["tenant"], connection_id)
    except ValueError as error:
        raise HTTPException(404, str(error)) from error
    except OAuthError as error:
        raise HTTPException(422, str(error)) from error
    audit(db, auth, "oauth.connection.refresh", "oauth_connection", connection_id)
    db.commit()
    return connection


@router.get("/api/oauth/callback")
def oauth_callback(code: str, state: str):
    try:
        connection = oauth_service.complete_authorization(state, code)
    except (OAuthError, ValueError) as error:
        return HTMLResponse(
            f"<html><body><h2>OAuth 授权失败</h2><p>{error}</p></body></html>",
            status_code=400,
        )
    return HTMLResponse(
        "<html><body><h2>OAuth 授权完成</h2>"
        f"<p>连接 {connection['provider']} / {connection['name']} 已连接，可以关闭此页面。</p>"
        "</body></html>"
    )
