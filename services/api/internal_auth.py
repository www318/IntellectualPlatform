"""内部服务间请求的 HMAC 签名验证与防重放（Batch 1）。

签名规范与 MCP 通道共用 ``ipx-mcp-context-v1``
（``services/mcp_server/auth.py``）：HMAC-SHA256 绑定
**版本 + tenant_id + user_id + agent_id + approval_id + Timestamp + Nonce +
Method + Path + SHA256(Body)**。任何字段被篡改（含把 body 里的 tenant_id
换成别人的）都会导致签名不匹配。

验证顺序（安全规范，不得调整）：
1. 签名（纯计算，失败即拒）；
2. 时间戳窗口（±CLOCK_SKEW_SECONDS）；
3. nonce 原子认领（``INSERT ... ON CONFLICT DO NOTHING``，重放即拒）；
4. 服务身份（agent_id 必须在 ``service_allowlist`` 注册名单内）；
5. 租户授权绑定（body/请求声明的 tenant 必须等于签名内 tenant）；
6. 以签名租户设置 PostgreSQL 上下文后执行。

注意：第 3 步需要数据库连接，而连接本身要带租户上下文——因此拆成
``begin_verification``（1+2，纯计算，返回签名租户、nonce 与签名上下文）与
``claim_nonce``（3）两段；端点在两者之间用**签名租户**建连（签名已验真，
来源可信），再做 4、5、6。``verify_signed_request`` 是测试/便捷用的一步式
封装。

secret 取 ``IPX_INTERNAL_HMAC_SECRET``（缺省回退 ``IPX_SECRET_KEY``），
文件优先（``<NAME>_FILE``），与其他读取点一致。
body 一律按**原始字节**签名（``canonical_body`` 仅在调用方持有 dict 时提供
键排序 JSON 规范化，客户端与服务端必须用同一种形式）。

设备通道旧常量 HMAC（``device_gateway.protocol.internal_token``）不满足
六元组约束，仅保留兼容，不再用于 /internal/context/* 端点。
"""
from __future__ import annotations

import hmac
import json
import os
import secrets
import time
import uuid

from services.mcp_server.auth import (
    HEADER_NONCE,
    HEADER_SIGNATURE,
    HEADER_TENANT,
    HEADER_TIMESTAMP,
    McpContext,
    canonical_signature,
)
from services.api.secrets import secret as _file_first_secret

SIGNATURE_HEADER = HEADER_SIGNATURE
TIMESTAMP_HEADER = HEADER_TIMESTAMP
NONCE_HEADER = HEADER_NONCE
TENANT_HEADER = HEADER_TENANT

CLOCK_SKEW_SECONDS = 300
NONCE_RETENTION_SECONDS = 3600

#: 服务间调用的默认身份（租户/用户链路由签名绑定，此处是调用方服务名）。
SERVICE_USER_ID = "svc:context"
SERVICE_AGENT_ID = "context-worker"

#: 注册过的内部服务身份（agent_id）。签名验真后还会校验调用方服务名在此
#: 白名单内——共享密钥持有者不能自称任意服务。可用
#: ``IPX_INTERNAL_SERVICE_ALLOWLIST``（逗号分隔）覆盖/扩展。
DEFAULT_SERVICE_ALLOWLIST = frozenset({
    "context-worker", "mcp-gateway", "device-gateway", "outbox-relay",
    "ingestion-worker", "agent-runtime", "collaboration-worker",
    "connector-sync", "feishu-worker", "team-dispatch", "workflow-worker",
})


def service_allowlist() -> frozenset[str]:
    raw = os.getenv("IPX_INTERNAL_SERVICE_ALLOWLIST", "").strip()
    if not raw:
        return DEFAULT_SERVICE_ALLOWLIST
    return frozenset(item.strip() for item in raw.split(",") if item.strip())


class InternalAuthError(Exception):
    """签名请求未通过验证。

    ``reason`` ∈ bad_signature/bad_timestamp/bad_nonce/replay/
    unknown_service/tenant_mismatch。
    """

    def __init__(self, reason: str) -> None:
        super().__init__(f"internal request rejected: {reason}")
        self.reason = reason


def _secret() -> str:
    # File first, like every other secret reader. Production mounts
    # ``IPX_INTERNAL_HMAC_SECRET_FILE`` and blanks the environment variable, so
    # reading only the environment here made the verifier check signatures
    # against the repository's public compose default: callers that sign with
    # the mounted file were rejected, and anyone who knew the default could
    # forge a signature.
    value = _file_first_secret("IPX_INTERNAL_HMAC_SECRET") or _file_first_secret("IPX_SECRET_KEY")
    if not value:
        raise RuntimeError(
            "the internal HMAC channel requires IPX_INTERNAL_HMAC_SECRET"
        )
    return value


def canonical_body(body: bytes | str | dict | None) -> bytes:
    """Body Hash 的规范化输入：bytes 原样；dict 按键排序 JSON；None 为空串。"""
    if body is None:
        return b""
    if isinstance(body, bytes):
        return body
    if isinstance(body, str):
        return body.encode("utf-8")
    return json.dumps(
        body, ensure_ascii=False, sort_keys=True, separators=(",", ":")
    ).encode("utf-8")


def compute_signature(
    method: str,
    path: str,
    *,
    timestamp: str,
    nonce: str,
    body: bytes | str | dict | None,
    tenant_id: str,
    user_id: str = SERVICE_USER_ID,
    agent_id: str = SERVICE_AGENT_ID,
    approval_id: str = "",
) -> str:
    context = McpContext(
        tenant_id=str(tenant_id),
        user_id=user_id,
        agent_id=agent_id,
        approval_id=approval_id,
        timestamp=str(timestamp),
        nonce=str(nonce),
    )
    return canonical_signature(
        _secret(), context, method, path, canonical_body(body)
    )


def signed_headers(
    method: str,
    path: str,
    *,
    tenant_id: str,
    body: bytes | str | dict | None = None,
    timestamp: str | None = None,
    nonce: str | None = None,
    user_id: str = SERVICE_USER_ID,
    agent_id: str = SERVICE_AGENT_ID,
    approval_id: str = "",
) -> dict[str, str]:
    """构建一次内部请求的完整签名头（客户端入口）。"""
    ts = timestamp if timestamp is not None else str(int(time.time()))
    nc = nonce if nonce is not None else secrets.token_hex(16)
    context = McpContext(
        tenant_id=str(tenant_id),
        user_id=user_id,
        agent_id=agent_id,
        approval_id=approval_id,
        timestamp=ts,
        nonce=nc,
    )
    from services.mcp_server.auth import HEADER_AGENT, HEADER_APPROVAL, HEADER_USER, HEADER_VERSION, SIGNATURE_VERSION

    return {
        HEADER_VERSION: SIGNATURE_VERSION,
        HEADER_TENANT: context.tenant_id,
        HEADER_USER: context.user_id,
        HEADER_AGENT: context.agent_id,
        HEADER_APPROVAL: context.approval_id,
        HEADER_TIMESTAMP: context.timestamp,
        HEADER_NONCE: context.nonce,
        HEADER_SIGNATURE: canonical_signature(
            _secret(), context, method, path, canonical_body(body)
        ),
    }


def _context_from_headers(headers) -> McpContext:
    """从请求头重建签名上下文（键不区分大小写）。"""
    def _get(name: str) -> str:
        value = headers.get(name)
        return (value or "").strip()

    return McpContext(
        tenant_id=_get(HEADER_TENANT),
        user_id=_get("x-ipx-user-id"),
        agent_id=_get("x-ipx-agent-id"),
        approval_id=_get("x-ipx-approval-id"),
        timestamp=_get(HEADER_TIMESTAMP),
        nonce=_get(HEADER_NONCE),
    )


def begin_verification(
    method: str,
    path: str,
    *,
    tenant_id: str,
    body: bytes | str | dict | None,
    headers,
    now: float | None = None,
) -> tuple[str, str, "McpContext"]:
    """验证顺序第 1、2 步：签名 + 时间戳窗口。返回 (签名租户, nonce, 签名上下文)。

    纯计算，不接触数据库；服务身份（第 4 步）由 ``authorize_service``、租户
    绑定（第 5 步）由 ``authorize_tenant`` 完成。
    ``tenant_id`` 是头缺失时的回退值（正常请求以签名头为准）。
    """
    context = _context_from_headers(headers)
    signature = headers.get(HEADER_SIGNATURE)
    if not signature or context.missing_required_fields():
        raise InternalAuthError("bad_signature")
    if not context.tenant_id:
        context = McpContext(
            tenant_id=str(tenant_id),
            user_id=context.user_id,
            agent_id=context.agent_id,
            approval_id=context.approval_id,
            timestamp=context.timestamp,
            nonce=context.nonce,
        )
    try:
        signed_tenant = str(uuid.UUID(context.tenant_id))
    except ValueError as error:
        raise InternalAuthError("tenant_mismatch") from error

    expected = canonical_signature(
        _secret(), context, method, path, canonical_body(body)
    )
    if not hmac.compare_digest(expected, (signature or "").strip().lower()):
        raise InternalAuthError("bad_signature")

    current = time.time() if now is None else now
    try:
        drift = abs(current - float(context.timestamp))
    except ValueError as error:
        raise InternalAuthError("bad_timestamp") from error
    if drift > CLOCK_SKEW_SECONDS:
        raise InternalAuthError("bad_timestamp")
    return signed_tenant, context.nonce, context


def claim_nonce(
    db,
    *,
    tenant_id: str,
    method: str,
    path: str,
    nonce: str,
    now: float | None = None,
) -> None:
    """验证顺序第 3 步：nonce 原子认领。重复使用即重放，抛 ``replay``。"""
    current = time.time() if now is None else now
    # PostgreSQL converts epoch seconds to an absolute timestamptz in any session zone.
    claimed = db.execute(
        "INSERT INTO internal_request_nonces(nonce,tenant_id,method,path,seen_at) "
        "VALUES(?,?,?,?,to_timestamp(?)) ON CONFLICT (nonce) DO NOTHING RETURNING nonce",
        (nonce, str(tenant_id), method.upper(), path, current),
    ).fetchone()
    db.execute(
        "DELETE FROM internal_request_nonces WHERE seen_at < now() - interval '"
        f"{NONCE_RETENTION_SECONDS} seconds'"
    )
    db.commit()
    if not claimed:
        raise InternalAuthError("replay")


def authorize_service(context: "McpContext") -> None:
    """验证顺序第 4 步：调用方服务名必须已注册（服务身份白名单）。

    签名验真只证明「持有共享密钥」，这一步把身份收窄到注册过的服务名，
    共享密钥泄露时也不能自称任意服务冒充审计主体。
    """
    if (context.agent_id or "").strip() not in service_allowlist():
        raise InternalAuthError("unknown_service")


def authorize_tenant(signed_tenant: str, claimed_tenant: str | None) -> None:
    """验证顺序第 5 步：请求声明的租户必须等于签名内租户（授权绑定）。"""
    if claimed_tenant is None:
        return
    if str(claimed_tenant) != str(signed_tenant):
        raise InternalAuthError("tenant_mismatch")


def verify_signed_request(
    db,
    method: str,
    path: str,
    *,
    tenant_id: str,
    body: bytes | str | dict | None,
    headers,
    now: float | None = None,
    claimed_tenant: str | None = None,
) -> str:
    """一步式验证（测试/便捷）：1→2→3→4→5，返回签名租户 id。

    ``db`` 仅用于 nonce 认领；调用方应以返回的租户做 ``database.connect``
    （第 6 步）后执行业务。生产端点用 ``begin_verification`` + ``claim_nonce``
    分段以保证「先验签再建连」的顺序。
    """
    signed_tenant, nonce, context = begin_verification(
        method, path, tenant_id=tenant_id, body=body, headers=headers, now=now
    )
    claim_nonce(
        db,
        tenant_id=signed_tenant,
        method=method,
        path=path,
        nonce=nonce,
        now=now,
    )
    authorize_service(context)
    authorize_tenant(
        signed_tenant, claimed_tenant if claimed_tenant is not None else tenant_id
    )
    return signed_tenant
