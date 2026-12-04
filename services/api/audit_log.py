"""审计流水的唯一写入路径。

数据库模式在 HTTP 请求里写审计，Temporal 模式在 Activity 里写。两者必须落到
同一张表、同一组字段，否则「同一次业务操作」在两个引擎下会留下不同的痕迹。

Temporal 的 Activity 允许重试，所以带 ``dedupe_key`` 的事件 ID 由租户、资源与
业务键确定性派生：重试写同一行，``ON CONFLICT (id) DO NOTHING`` 保证幂等。
"""
from __future__ import annotations

import json
import logging
import uuid

logger = logging.getLogger("ipx.audit")

#: 固定命名空间，保证同一个 dedupe_key 在任何进程里都派生出同一个事件 ID。
_NAMESPACE = uuid.uuid5(uuid.NAMESPACE_URL, "ipx.audit")


def event_id(*parts: str) -> str:
    return str(uuid.uuid5(_NAMESPACE, "\x1f".join(parts)))


def record_event(db, *, tenant_id: str, user_id: str | None, action: str,
                 resource_type: str, resource_id: str, details: dict | None = None,
                 dedupe_key: str | None = None) -> str:
    """写一条审计；``dedupe_key`` 非空时事件 ID 稳定，可安全重复调用。"""
    identifier = (
        event_id(str(tenant_id), str(resource_id), dedupe_key)
        if dedupe_key
        else str(uuid.uuid4())
    )
    db.execute(
        "INSERT INTO audit_logs(id,tenant_id,user_id,action,resource_type,resource_id,details) "
        "VALUES(?,?,?,?,?,?,?) ON CONFLICT (id) DO NOTHING",
        (
            identifier,
            str(tenant_id),
            str(user_id) if user_id else None,
            action,
            resource_type,
            str(resource_id),
            json.dumps(details or {}, ensure_ascii=False),
        ),
    )
    return identifier


def record_security_event(
    db,
    *,
    tenant_id: str | None,
    event: str,
    outcome: str,
    actor: str | None = None,
    detail: dict | None = None,
    dedupe_key: str | None = None,
) -> str | None:
    """记录安全类事件（拒绝访问 / 跨租户尝试 / 管理操作）。

    落在 ``audit_logs``（``action='security.*'``，``details.outcome`` 标注
    allowed/denied），不另建表——审计表已有租户 RLS 与查询面。**尽力而为**：
    写失败只吞掉，绝不阻断业务/拒绝响应本身。``tenant_id`` 不可得时跳过
    （未认证攻击无租户归属）。
    """
    if not tenant_id:
        return None
    # audit_logs.user_id 是 uuid 列：actor 是服务名（svc:*）等非 UUID 时放
    # details.actor，避免类型转换把整条审计吞掉。
    actor_label = str(actor or "")
    actor_uuid: str | None = None
    if actor_label:
        try:
            actor_uuid = str(uuid.UUID(actor_label))
        except ValueError:
            actor_uuid = None
    payload = {
        "outcome": outcome,
        "event": event,
        "actor": actor_label,
        **(detail or {}),
    }
    # audit_logs 的 user 同步触发器要求 user_id 真实存在于 users 表；伪造/跨库
    # 身份会撞 FK。失败降级为纯 details.actor 记录（回滚后重试，绝不丢事件）。
    for candidate in (actor_uuid, None):
        try:
            identifier = record_event(
                db,
                tenant_id=str(tenant_id),
                user_id=candidate,
                action=f"security.{event}",
                resource_type="security",
                resource_id=str(event),
                details=payload,
                dedupe_key=dedupe_key,
            )
            # 拒绝路径上没有后续业务提交，这里必须自提交，否则事件随连接关闭丢失。
            db.commit()
            return identifier
        except Exception:
            # A failed audit write must be visible, not silently swallowed.
            logger.exception("audit event write failed: %s", event)
            try:
                db.rollback()
            except Exception:
                logger.exception("audit rollback failed")
    return None
