"""OAuth 2.0 / PKCE 与令牌加密。

参考 Nango 的「连接记录 + token 生命周期」设计，但不引入其代码或许可限制：
- 支持授权码 + PKCE；
- 支持 refresh_token 刷新；
- 令牌使用 ``IPX_SECRET_KEY`` 派生的 Fernet 密钥加密后落库；
- provider 元数据在代码内注册，客户端凭证只引用环境变量名。

密钥读取顺序与 ``services.api.secrets.secret`` 一致（``<NAME>_FILE`` 优先，再
环境变量）。这里不直接复用那个函数：packages 不应反向依赖 services。
"""
from __future__ import annotations

import base64
import hashlib
import json
import logging
import os
import secrets
import time
from dataclasses import dataclass, field
from urllib.parse import urlencode

import httpx

logger = logging.getLogger(__name__)


class OAuthError(RuntimeError):
    pass


@dataclass(frozen=True)
class OAuthProvider:
    name: str
    authorize_url: str
    token_url: str
    scopes: tuple[str, ...] = ()
    extra_auth_params: dict[str, str] = field(default_factory=dict)


PROVIDERS: dict[str, OAuthProvider] = {
    "github": OAuthProvider(
        "github",
        "https://github.com/login/oauth/authorize",
        "https://github.com/login/oauth/access_token",
        ("repo", "read:org"),
    ),
    "google": OAuthProvider(
        "google",
        "https://accounts.google.com/o/oauth2/v2/auth",
        "https://oauth2.googleapis.com/token",
        ("https://www.googleapis.com/auth/drive.readonly",),
        {"access_type": "offline", "prompt": "consent"},
    ),
    "feishu": OAuthProvider(
        "feishu",
        "https://accounts.feishu.cn/open-apis/authen/v1/authorize",
        "https://open.feishu.cn/open-apis/authen/v2/oauth/token",
    ),
}


@dataclass
class OAuthToken:
    access_token: str
    refresh_token: str = ""
    token_type: str = "Bearer"
    scope: str = ""
    expires_at: float = 0.0

    @property
    def expired(self) -> bool:
        return bool(self.expires_at) and self.expires_at <= time.time() + 60

    def to_dict(self) -> dict:
        return {
            "access_token": self.access_token,
            "refresh_token": self.refresh_token,
            "token_type": self.token_type,
            "scope": self.scope,
            "expires_at": self.expires_at,
        }

    @classmethod
    def from_dict(cls, payload: dict) -> "OAuthToken":
        return cls(
            access_token=str(payload.get("access_token", "")),
            refresh_token=str(payload.get("refresh_token", "")),
            token_type=str(payload.get("token_type", "Bearer")),
            scope=str(payload.get("scope", "")),
            expires_at=float(payload.get("expires_at") or 0),
        )


def _fernet(secret: str):
    from cryptography.fernet import Fernet

    key = base64.urlsafe_b64encode(hashlib.sha256(secret.encode("utf-8")).digest())
    return Fernet(key)


def _read_secret(name: str) -> str:
    """Read ``<NAME>_FILE`` when present, otherwise ``<NAME>``.

    File-based injection is what Docker/Kubernetes secrets use, and production
    only supplies the key that way. A file that is set but unreadable or empty
    is logged and then falls back to the environment, exactly like
    ``services.api.secrets.secret``; in strict mode the worker's startup
    validation refuses to start in that situation.
    """
    path = os.getenv(f"{name}_FILE", "").strip()
    if path:
        try:
            with open(path, encoding="utf-8") as handle:
                value = handle.read().strip()
        except OSError as error:
            logger.error("could not read secret file for %s: %s", name, error)
        else:
            if value:
                return value
            logger.error("secret file for %s is empty: %s", name, path)
    return os.getenv(name, "").strip()


def secret_key() -> str:
    value = _read_secret("IPX_SECRET_KEY") or _read_secret("IPX_JWT_SECRET")
    if not value:
        raise OAuthError("IPX_SECRET_KEY is required to encrypt OAuth tokens")
    return value


class TokenCipher:
    def __init__(self, secret: str | None = None) -> None:
        self._fernet = _fernet(secret or secret_key())

    def encrypt(self, token: OAuthToken) -> str:
        return self._fernet.encrypt(json.dumps(token.to_dict(), separators=(",", ":")).encode()).decode()

    def decrypt(self, value: str) -> OAuthToken:
        if not value:
            raise OAuthError("OAuth token is empty")
        try:
            payload = json.loads(self._fernet.decrypt(value.encode()).decode())
        except Exception as error:
            raise OAuthError("could not decrypt OAuth token") from error
        return OAuthToken.from_dict(payload)


def pkce_pair() -> tuple[str, str]:
    verifier = secrets.token_urlsafe(64)
    challenge = base64.urlsafe_b64encode(
        hashlib.sha256(verifier.encode("ascii")).digest()
    ).decode().rstrip("=")
    return verifier, challenge


def provider(name: str) -> OAuthProvider:
    item = PROVIDERS.get((name or "").strip().lower())
    if item is None:
        raise OAuthError(f"unsupported OAuth provider: {name}")
    return item


def authorize_url(
    provider_name: str,
    client_id: str,
    redirect_uri: str,
    state: str,
    code_challenge: str = "",
    scopes: tuple[str, ...] | None = None,
) -> str:
    spec = provider(provider_name)
    params = {
        "client_id": client_id,
        "redirect_uri": redirect_uri,
        "response_type": "code",
        "state": state,
        **spec.extra_auth_params,
    }
    selected = scopes if scopes is not None else spec.scopes
    if selected:
        params["scope"] = " ".join(selected)
    if code_challenge:
        params["code_challenge"] = code_challenge
        params["code_challenge_method"] = "S256"
    return f"{spec.authorize_url}?{urlencode(params)}"


def _request_token(
    provider_name: str,
    client_id: str,
    client_secret: str,
    data: dict,
    client: httpx.Client | None = None,
) -> OAuthToken:
    spec = provider(provider_name)
    owns_client = client is None
    client = client or httpx.Client(timeout=20.0)
    try:
        response = client.post(
            spec.token_url,
            data=data,
            headers={"Accept": "application/json", "Content-Type": "application/x-www-form-urlencoded"},
            auth=(client_id, client_secret),
        )
    finally:
        if owns_client:
            client.close()
    if response.status_code >= 400:
        raise OAuthError(f"OAuth token endpoint returned HTTP {response.status_code}: {response.text[:200]}")
    try:
        payload = response.json()
    except ValueError as error:
        raise OAuthError("OAuth token endpoint returned invalid JSON") from error
    # 飞书等 provider 把结果包在 data 里。
    if isinstance(payload.get("data"), dict):
        payload = payload["data"]
    access_token = str(payload.get("access_token") or "")
    if not access_token:
        raise OAuthError(f"OAuth token response has no access_token: {payload.get('error') or payload}")
    expires_in = payload.get("expires_in")
    return OAuthToken(
        access_token=access_token,
        refresh_token=str(payload.get("refresh_token") or ""),
        token_type=str(payload.get("token_type") or "Bearer"),
        scope=str(payload.get("scope") or ""),
        expires_at=time.time() + int(expires_in) if expires_in else 0.0,
    )


def exchange_code(
    provider_name: str,
    client_id: str,
    client_secret: str,
    code: str,
    redirect_uri: str,
    code_verifier: str = "",
    client: httpx.Client | None = None,
) -> OAuthToken:
    data = {"grant_type": "authorization_code", "code": code, "redirect_uri": redirect_uri}
    if code_verifier:
        data["code_verifier"] = code_verifier
    return _request_token(provider_name, client_id, client_secret, data, client)


def refresh(
    provider_name: str,
    client_id: str,
    client_secret: str,
    token: OAuthToken,
    client: httpx.Client | None = None,
) -> OAuthToken:
    if not token.refresh_token:
        raise OAuthError("OAuth connection has no refresh_token")
    refreshed = _request_token(
        provider_name, client_id, client_secret,
        {"grant_type": "refresh_token", "refresh_token": token.refresh_token},
        client,
    )
    if not refreshed.refresh_token:
        refreshed.refresh_token = token.refresh_token
    return refreshed
