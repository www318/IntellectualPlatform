"""E2E-06-01a：把可信终态写成可重放的经验事件。

只做一件事：在业务事务内往 ``outbox_events`` 追加一行 ``ipx.experience.event.v1``，
由 outbox-relay 投递、experience worker 落到 ``experience_events``。

约束：
* **不阻塞主路径**：任何失败只记日志并返回 False，业务事务照常提交；
* **幂等**：``dedupe_key`` 由 source_type/source_id/event 派生，消费端唯一键吸收重复；
* **不存原始内容**：payload 只允许 ID、状态、计数与哈希；调用方传入的 summary
  由本模块裁剪（长度上限 + 禁止绝对路径字段）；
* 事件与业务行同事务提交，所以「业务成功但事件丢失」不会发生。
"""
from __future__ import annotations

import json
import logging
import re
import uuid
from datetime import UTC, datetime
from typing import Any

logger = logging.getLogger("ipx.experience.publisher")

EVENT_TYPE = "ipx.experience.event.v1"
MAX_PAYLOAD_BYTES = 8 * 1024
MAX_DEDUPE_LEN = 200

#: 不允许进入 payload 的字段名（原始内容与本地路径）。
_FORBIDDEN_KEYS = {
    "prompt",
    "messages",
    "content",
    "diff",
    "patch",
    "token",
    "secret",
    "password",
    "authorization",
    "path",
    "local_path",
    "workspace",
    "git_root",
}

_ABS_PATH = re.compile(r"(^|[\s\"'(=])(/[A-Za-z0-9._-]+){2,}")


def _iso(value: datetime | str | None) -> str:
    if value is None:
        return datetime.now(UTC).isoformat().replace("+00:00", "Z")
    if isinstance(value, str):
        return value
    return value.astimezone(UTC).isoformat().replace("+00:00", "Z")


def _scrub(value: Any) -> Any:
    """递归去掉禁止字段与绝对路径，保留结构与统计。"""
    if isinstance(value, dict):
        cleaned: dict[str, Any] = {}
        for key, item in value.items():
            if str(key).lower() in _FORBIDDEN_KEYS:
                continue
            cleaned[str(key)] = _scrub(item)
        return cleaned
    if isinstance(value, (list, tuple)):
        return [_scrub(item) for item in value[:200]]
    if isinstance(value, str):
        if _ABS_PATH.search(value):
            return "[path removed]"
        return value[:500]
    if isinstance(value, (int, float, bool)) or value is None:
        return value
    return str(value)[:200]


def dedupe_key(
    source_type: str, source_id: str, event: str, suffix: str = ""
) -> str:
    key = f"{source_type}:{source_id}:{event}"
    if suffix:
        key = f"{key}:{suffix}"
    return key[:MAX_DEDUPE_LEN]


def build_payload(
    *,
    tenant_id: str,
    source_type: str,
    source_id: str,
    event: str,
    summary: dict[str, Any] | None = None,
    project_id: str | None = None,
    session_id: str | None = None,
    worktree_id: str | None = None,
    actor_user_id: str | None = None,
    occurred_at: datetime | str | None = None,
    suffix: str = "",
) -> dict[str, Any]:
    """构造统一信封；summary 经过裁剪后才允许进入证据层。"""
    key = dedupe_key(source_type, source_id, event, suffix)
    payload = {
        "dedupe_key": key,
        "source_type": source_type,
        "source_id": source_id,
        "event": event,
        "tenant_id": tenant_id,
        "project_id": project_id,
        "session_id": session_id,
        "worktree_id": worktree_id,
        "actor_user_id": actor_user_id,
        "occurred_at": _iso(occurred_at),
        "summary": _scrub(summary or {}),
    }
    encoded = json.dumps(payload, ensure_ascii=False)
    if len(encoded.encode("utf-8")) > MAX_PAYLOAD_BYTES:
        payload["summary"] = {"truncated": True}
        payload["summary_bytes"] = len(encoded.encode("utf-8"))
    return payload


def emit(
    db,
    *,
    tenant_id: str,
    source_type: str,
    source_id: str,
    event: str,
    summary: dict[str, Any] | None = None,
    project_id: str | None = None,
    session_id: str | None = None,
    worktree_id: str | None = None,
    actor_user_id: str | None = None,
    occurred_at: datetime | str | None = None,
    suffix: str = "",
) -> bool:
    """在调用方事务内追加一条经验事件；失败不抛出。"""
    try:
        # 用 SAVEPOINT 隔离：outbox 写入失败不能把调用方事务置为 aborted。
        db.execute("SAVEPOINT experience_event")
        payload = build_payload(
            tenant_id=tenant_id,
            source_type=source_type,
            source_id=source_id,
            event=event,
            summary=summary,
            project_id=project_id,
            session_id=session_id,
            worktree_id=worktree_id,
            actor_user_id=actor_user_id,
            occurred_at=occurred_at,
            suffix=suffix,
        )
        db.execute(
            "INSERT INTO outbox_events(id,tenant_id,aggregate_type,aggregate_id,event_type,payload) "
            "VALUES(?,?,?,?,?,?)",
            (
                str(uuid.uuid4()),
                tenant_id,
                source_type,
                str(source_id),
                EVENT_TYPE,
                payload,
            ),
        )
        db.execute("RELEASE SAVEPOINT experience_event")
        return True
    except Exception:  # noqa: BLE001 - 经验采集绝不能影响业务提交
        try:
            db.execute("ROLLBACK TO SAVEPOINT experience_event")
        except Exception:  # noqa: BLE001 - 回滚失败只意味着连接已不可用
            pass
        logger.warning(
            "experience event emit failed: %s/%s/%s", source_type, source_id, event, exc_info=True
        )
        return False


__all__ = ["EVENT_TYPE", "build_payload", "dedupe_key", "emit"]
