"""A2A 网关的身份校验、请求级防重放与调用上下文构建。

三件事各自解决不同的问题，不要互相替代：

* **令牌校验** 回答「你是谁」：按组织登记的 issuer + JWKS 验签，只接受 RS/ES。
* **请求级防重放** 回答「这是不是同一次请求」：Bearer Token 在有效期内可以
  重复使用，但同一个 nonce 在时间窗内只能用一次。TLS 保护不了已经泄露的令牌。
* **任务幂等键** 回答「这是不是同一个任务」：与 nonce 是两套机制，幂等键在
  整个任务生命周期内有效，nonce 只在一次请求内有效。

校验失败一律拒绝：JWKS 取不到、kid 对不上、时间戳超窗、nonce 重复，都不会
退化成「先放行再说」。
"""
from __future__ import annotations

import time
import uuid
from typing import Any

from a2a.auth.user import User
from a2a.server.context import ServerCallContext
from a2a.server.routes.common import ServerCallContextBuilder
from starlette.requests import Request

from services.a2a import identity
from services.a2a.server import config

#: 会改变服务端状态的方法：这些请求必须带 nonce。
MUTATING_METHODS = frozenset({"SendMessage", "SendStreamingMessage", "CancelTask"})

#: 会创建或推进任务的方法：这些请求必须带幂等键，并且要在建任务之前过信任闸门。
SUBMIT_METHODS = frozenset({"SendMessage", "SendStreamingMessage"})

NONCE_HEADER = "x-a2a-nonce"
TIMESTAMP_HEADER = "x-a2a-timestamp"
IDEMPOTENCY_HEADER = "idempotency-key"
CORRELATION_HEADERS = ("traceparent", "x-request-id")

#: 幂等键派生任务 id 的命名空间。任务 id 由（租户, 组织, 幂等键）唯一确定，
#: 因此同一个键的重复提交落到同一个协议任务上，而不是产生第二个任务。
TASK_ID_NAMESPACE = uuid.UUID("6f1f2f2c-6a2f-4a1e-9f0e-2b7d1c4a5e11")


class GatewayError(Exception):
    """网关在进入协议处理器之前拒绝请求。"""

    def __init__(self, status: int, message: str, code: int = -32001) -> None:
        super().__init__(message)
        self.status = status
        self.message = message
        self.code = code


class OrganizationUser(User):
    """把通过校验的外部组织呈现为 SDK 的 User。"""

    def __init__(self, name: str) -> None:
        self._name = name

    @property
    def is_authenticated(self) -> bool:
        return True

    @property
    def user_name(self) -> str:
        return self._name


def bearer_token(headers: dict[str, str]) -> str:
    authorization = headers.get("authorization", "")
    if not authorization.lower().startswith("bearer "):
        raise GatewayError(401, "缺少 Bearer 令牌")
    token = authorization[7:].strip()
    if not token:
        raise GatewayError(401, "Bearer 令牌为空")
    return token


def authenticate(db, *, tenant_id: str, headers: dict[str, str]) -> identity.IdentityContext:
    """校验入站令牌。身份失败一律 401，不泄露「哪一步」之外的内部细节。"""
    token = bearer_token(headers)
    try:
        return identity.validate_access_token(
            db,
            tenant_id=tenant_id,
            token=token,
            audience=config.audience(),
            required_scopes=config.REQUIRED_SCOPES,
        )
    except identity.IdentityError as error:
        raise GatewayError(401, str(error)) from error


def consume_nonce(
    db,
    *,
    tenant_id: str,
    organization_id: str,
    headers: dict[str, str],
) -> str:
    """登记一次请求的 nonce；重复即拒绝。

    时间戳必须落在窗口内，否则一个被截获的旧请求可以无限期重放。窗口只做
    粗粒度控制，真正的唯一性由 ``a2a_request_nonces`` 的唯一约束保证。
    """
    nonce = (headers.get(NONCE_HEADER) or "").strip()
    if not nonce or len(nonce) > 128:
        raise GatewayError(400, f"缺少或非法的 {NONCE_HEADER}")
    raw = (headers.get(TIMESTAMP_HEADER) or "").strip()
    try:
        issued = int(raw)
    except ValueError as error:
        raise GatewayError(400, f"缺少或非法的 {TIMESTAMP_HEADER}") from error
    window = config.nonce_window_seconds()
    if abs(int(time.time()) - issued) > window:
        raise GatewayError(400, f"请求时间戳超出 {window} 秒窗口")
    expires_at = issued + window
    try:
        db.execute(
            "INSERT INTO a2a_request_nonces(id,tenant_id,organization_id,nonce,expires_at) "
            "VALUES(?,?,?,?,to_timestamp(?))",
            (str(uuid.uuid4()), tenant_id, organization_id, nonce, expires_at),
        )
        db.commit()
    except Exception as error:  # 唯一约束冲突 = 重放
        db.rollback()
        if "duplicate key" in str(error) or "unique" in str(error).lower():
            raise GatewayError(409, "请求 nonce 已被使用，疑似重放") from error
        raise
    return nonce


def idempotency_key(headers: dict[str, str]) -> str:
    key = (headers.get(IDEMPOTENCY_HEADER) or "").strip()
    if not key or len(key) > 200:
        raise GatewayError(400, f"缺少或非法的 {IDEMPOTENCY_HEADER}")
    return key


def derive_task_id(*, tenant_id: str, organization_id: str, key: str) -> str:
    return str(uuid.uuid5(TASK_ID_NAMESPACE, f"{tenant_id}:{organization_id}:{key}"))


def derive_context_id(*, tenant_id: str, organization_id: str, key: str) -> str:
    """会话 id 与任务 id 一样由幂等键派生，重复提交才能落到同一个会话里。"""
    return str(uuid.uuid5(TASK_ID_NAMESPACE, f"context:{tenant_id}:{organization_id}:{key}"))


def correlation_id(headers: dict[str, str]) -> str:
    for name in CORRELATION_HEADERS:
        value = (headers.get(name) or "").strip()
        if value:
            return value[:200]
    return ""


def requested_skill(params: Any) -> tuple[str, str]:
    """从请求 metadata 里取出要执行的 Skill 与数据级别。

    A2A 没有「指定技能」的标准字段，IPX 用标准 metadata 承载它，而不是自造
    一个协议对象。取不到技能就无法做授权判断，因此缺失即拒绝。
    """
    metadata = params.get("metadata") if isinstance(params, dict) else None
    if not isinstance(metadata, dict):
        metadata = {}
    message = params.get("message") if isinstance(params, dict) else None
    if isinstance(message, dict) and isinstance(message.get("metadata"), dict):
        merged = {**message["metadata"], **metadata}
    else:
        merged = dict(metadata)
    skill_id = str(merged.get("skillId") or "").strip()
    classification = str(merged.get("dataClassification") or "public").strip().lower()
    return skill_id, classification


class IpxContextBuilder(ServerCallContextBuilder):
    """把网关已经确认的身份带进 SDK 的调用上下文。

    网关负责校验，这里只做搬运：SDK 的版本校验依赖 ``state['headers']``，
    少了它协议版本会被当成 0.3。
    """

    def build(self, request: Request) -> ServerCallContext:
        gateway = request.scope.get("ipx.a2a") or {}
        identity_context = gateway.get("identity")
        state: dict[str, Any] = {
            "headers": dict(request.headers),
            "tenant_id": gateway.get("tenant_id", ""),
            "tenant_slug": gateway.get("tenant_slug", ""),
            "identity": identity_context,
            "method": gateway.get("method", ""),
            "idempotency_key": gateway.get("idempotency_key", ""),
            "request_nonce": gateway.get("request_nonce", ""),
            "correlation_id": gateway.get("correlation_id", ""),
            "skill_id": gateway.get("skill_id", ""),
            "data_classification": gateway.get("data_classification", "public"),
        }
        user = (
            OrganizationUser(identity_context.organization_slug)
            if identity_context is not None
            else None
        )
        context = ServerCallContext(state=state)
        if user is not None:
            context.user = user
        from a2a.extensions.common import HTTP_EXTENSION_HEADER, get_requested_extensions

        context.requested_extensions = get_requested_extensions(
            request.headers.getlist(HTTP_EXTENSION_HEADER)
        )
        return context
