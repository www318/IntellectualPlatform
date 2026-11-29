"""审计流水的唯一写入路径。

数据库模式在 HTTP 请求里写审计，Temporal 模式在 Activity 里写。两者必须落到
同一张表、同一组字段，否则「同一次业务操作」在两个引擎下会留下不同的痕迹。

Temporal 的 Activity 允许重试，所以带 ``dedupe_key`` 的事件 ID 由租户、资源与
业务键确定性派生：重试写同一行，``ON CONFLICT (id) DO NOTHING`` 保证幂等。
"""
from __future__ import annotations

import json
import uuid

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
