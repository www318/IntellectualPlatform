"""A2A 出站认证：OAuth 2.0 Client Credentials 取令牌。

密钥从凭证引用解析，只出现在请求体里，不进 URL、不进日志、不落库。
令牌端点是用户配置的外部地址，因此同样要过 SSRF 校验并强制 https。
"""
from __future__ import annotations

import logging
from typing import Any

import httpx

from services.a2a import identity
from services.a2a.discovery import assert_safe_https
from services.web_search.security import UnsafeURLError

logger = logging.getLogger("ipx.a2a.oauth")

DEFAULT_TIMEOUT_SECONDS = 10.0
#: 响应体上限。令牌响应只有几百字节，放宽上限等于给对端一个放大攻击面。
MAX_RESPONSE_BYTES = 64 * 1024


class OAuthError(RuntimeError):
    """取令牌失败：配置缺失、端点不安全、对方拒绝或响应不合法。"""


async def fetch_client_credentials_token(
    db,
    *,
    tenant_id: str,
    oauth_client_id: str,
    scopes: tuple[str, ...] = (),
    timeout: float = DEFAULT_TIMEOUT_SECONDS,
    transport: httpx.AsyncBaseTransport | None = None,
) -> dict[str, Any]:
    """向合作组织的令牌端点换取访问令牌。

    返回 ``access_token`` / ``token_type`` / ``expires_in``。令牌本身不落库：
    它是短期凭证，缓存策略属于 A2A Client 阶段。
    """
    client = db.execute(
        "SELECT * FROM a2a_oauth_clients WHERE tenant_id=? AND id=?", (tenant_id, oauth_client_id)
    ).fetchone()
    if client is None:
        raise OAuthError("OAuth 客户端不存在")
    if client["status"] != "active":
        raise OAuthError("OAuth 客户端已停用")

    try:
        endpoint = assert_safe_https(client["token_endpoint"])
    except UnsafeURLError as error:
        raise OAuthError(f"令牌端点不安全：{error}") from error

    credential = identity.active_credential(db, tenant_id, oauth_client_id)
    if credential is None:
        raise OAuthError("该客户端没有可用凭证")
    client_secret = identity.resolve_client_secret(credential)

    payload = {
        "grant_type": "client_credentials",
        "client_id": client["client_id"],
        "client_secret": client_secret,
    }
    requested = list(scopes) or identity.decode_json(client["scopes"]) or []
    if requested:
        payload["scope"] = " ".join(requested)

    try:
        async with httpx.AsyncClient(timeout=timeout, transport=transport, follow_redirects=False) as http:
            response = await http.post(endpoint, data=payload, headers={"Accept": "application/json"})
    except httpx.HTTPError as error:
        # 只记录端点与错误类型：请求体里有密钥，不能进日志。
        logger.warning("a2a token request failed for %s: %s", endpoint, type(error).__name__)
        raise OAuthError("令牌端点请求失败") from error

    if response.status_code >= 400:
        raise OAuthError(f"令牌端点返回 HTTP {response.status_code}")
    if len(response.content) > MAX_RESPONSE_BYTES:
        raise OAuthError("令牌响应超过大小上限")
    try:
        body = response.json()
    except ValueError as error:
        raise OAuthError("令牌响应不是合法 JSON") from error
    if not isinstance(body, dict) or not body.get("access_token"):
        raise OAuthError("令牌响应缺少 access_token")
    return {
        "access_token": body["access_token"],
        "token_type": body.get("token_type", "Bearer"),
        "expires_in": int(body.get("expires_in") or 0),
        "scope": body.get("scope", ""),
    }
