"""调用级上下文快照：保存、读取与保留策略。

一个 Run 可能有多份快照（规划、工具后再次规划、回答、重试），每份绑定一次
真实模型调用。快照只回答「这次调用了什么、为什么」，不授予任何权限：
读取时仍按租户与 run 可见性复核，撤销文档访问后不能靠历史快照绕过 ACL。
"""

from __future__ import annotations

import json
import os
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any, Iterable, Mapping, Sequence

from .attachments import ChatAttachment
from .bundle import estimate_tokens

#: 正文保留天数；0 表示只保留元信息与摘要，不支持正文恢复。
DEFAULT_RETENTION_DAYS = 14

#: bundle 分区到快照条目类型的映射，保持与执行事件里的分区名一致。
SECTION_KIND = {
    "conventions": "convention",
    "memories": "memory",
    "facts": "fact",
    "skills": "skill",
    "guidance": "guidance",
}

_STATUS_VALUES = {"assembled", "dispatching", "dispatched", "failed", "unknown"}
_ITEM_STATUS = {"included", "partial", "omitted", "blocked"}


def retention_days() -> int:
    raw = os.getenv("IPX_CONTEXT_SNAPSHOT_RETENTION_DAYS", str(DEFAULT_RETENTION_DAYS))
    try:
        return max(0, int(raw))
    except (TypeError, ValueError):
        return DEFAULT_RETENTION_DAYS


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _retained_until(days: int) -> datetime | None:
    return None if days <= 0 else _now() + timedelta(days=days)


def _new_id() -> str:
    return str(uuid.uuid4())


def build_items(
    bundle_bill: Mapping[str, Any] | None,
    attachments: Sequence[ChatAttachment] = (),
    *,
    extras: Iterable[Mapping[str, Any]] = (),
    retain_content: bool = True,
) -> list[dict[str, Any]]:
    """把「分区账单 + 用户附件 + 额外条目」展开成逐项回执。

    bundle 分区本身不保留正文（正文可能来自规范/记忆，不适合复制进快照）；
    用户主动附带的材料在保留期内可以恢复正文。
    """
    items: list[dict[str, Any]] = []
    for section in (bundle_bill or {}).get("sections") or []:
        if not isinstance(section, Mapping):
            continue
        name = str(section.get("section") or "")
        if not name or name == "attachments":
            continue
        dropped = int(section.get("dropped") or 0)
        items.append(
            {
                "item_ref": "",
                "kind": SECTION_KIND.get(name, "retrieval"),
                "label": name,
                "status": "partial" if section.get("truncated") else "included",
                "reason_code": "section_truncated" if section.get("truncated") else "",
                "estimated_tokens": max(0, int(section.get("tokens") or 0)),
                "bytes": max(0, int(section.get("chars") or 0)),
                "chars": max(0, int(section.get("chars") or 0)),
                "content": None,
                "source_version": "",
                "content_hash": "",
                "line_start": None,
                "line_end": None,
                "extra": {"items": int(section.get("items") or 0), "dropped": dropped},
            }
        )
    for attachment in attachments:
        items.append(
            {
                "item_ref": attachment.id,
                "kind": attachment.kind,
                "label": attachment.label,
                "status": "partial" if attachment.truncated else "included",
                "reason_code": "truncated" if attachment.truncated else "",
                "estimated_tokens": estimate_tokens(attachment.content),
                "bytes": attachment.bytes,
                "chars": attachment.chars,
                "content": attachment.content if retain_content else None,
                "source_version": attachment.origin,
                "content_hash": attachment.content_hash,
                "line_start": attachment.line_start,
                "line_end": attachment.line_end,
                "extra": {"relative_path": attachment.relative_path},
            }
        )
    for entry in extras:
        status = str(entry.get("status") or "included")
        items.append(
            {
                "item_ref": str(entry.get("id") or ""),
                "kind": str(entry.get("kind") or "retrieval")[:24],
                "label": str(entry.get("label") or "")[:200],
                "status": status if status in _ITEM_STATUS else "included",
                "reason_code": str(entry.get("reason_code") or "")[:48],
                "estimated_tokens": max(0, int(entry.get("estimated_tokens") or 0)),
                "bytes": 0,
                "chars": 0,
                "content": None,
                "source_version": "",
                "content_hash": "",
                "line_start": None,
                "line_end": None,
                "extra": {},
            }
        )
    return items


def build_snapshot(
    *,
    items: Sequence[Mapping[str, Any]],
    model: str,
    limits: Mapping[str, Any],
    phase: str = "answer",
    attempt: int = 1,
    invocation_id: str = "",
    model_profile_id: str = "",
    measured_tokens: int = 0,
    budget_tokens: int = 0,
    coverage: str = "model_request",
    policy_revision: str = "",
    truncated: bool = False,
) -> dict[str, Any]:
    included = [item for item in items if item.get("status") in {"included", "partial"}]
    omitted = [item for item in items if item.get("status") in {"omitted", "blocked"}]
    return {
        "phase": phase,
        "attempt": max(1, int(attempt)),
        "invocation_id": invocation_id[:64],
        "model": model[:120],
        "model_profile_id": model_profile_id[:64],
        "status": "assembled",
        "coverage": coverage[:24],
        "estimate_method": str(limits.get("estimate_method") or "chars_per_model")[:40],
        "estimated_input_tokens": max(0, int(measured_tokens)),
        "budget_tokens": max(0, int(budget_tokens)),
        "context_window": max(0, int(limits.get("context_window") or 0)),
        "max_output_tokens": max(0, int(limits.get("max_output") or 0)),
        "safe_margin_tokens": max(0, int(limits.get("safe_margin") or 0)),
        "truncated": bool(truncated) or bool(omitted),
        "included_count": len(included),
        "omitted_count": len(omitted),
        "policy_revision": policy_revision[:40],
        "items": list(items),
    }


def save_snapshot(
    db,
    *,
    tenant_id: str,
    user_id: str | None,
    run_id: str,
    snapshot: Mapping[str, Any],
) -> dict[str, Any]:
    """写入快照与条目，返回给事件流的最小摘要（不含正文）。"""
    snapshot_id = _new_id()
    status = str(snapshot.get("status") or "assembled")
    if status not in _STATUS_VALUES:
        status = "assembled"
    days = retention_days()
    retained_until = _retained_until(days)
    db.execute(
        "INSERT INTO context_snapshots"
        "(id,tenant_id,run_id,user_id,invocation_id,phase,attempt,model,model_profile_id,status,"
        "coverage,estimate_method,estimated_input_tokens,budget_tokens,context_window,"
        "max_output_tokens,safe_margin_tokens,truncated,included_count,omitted_count,policy_revision) "
        "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
        (
            snapshot_id,
            tenant_id,
            run_id,
            user_id,
            str(snapshot.get("invocation_id") or ""),
            str(snapshot.get("phase") or "answer")[:24],
            max(1, int(snapshot.get("attempt") or 1)),
            str(snapshot.get("model") or "")[:120],
            str(snapshot.get("model_profile_id") or "")[:64],
            status,
            str(snapshot.get("coverage") or "model_request")[:24],
            str(snapshot.get("estimate_method") or "chars_per_model")[:40],
            max(0, int(snapshot.get("estimated_input_tokens") or 0)),
            max(0, int(snapshot.get("budget_tokens") or 0)),
            max(0, int(snapshot.get("context_window") or 0)),
            max(0, int(snapshot.get("max_output_tokens") or 0)),
            max(0, int(snapshot.get("safe_margin_tokens") or 0)),
            bool(snapshot.get("truncated")),
            max(0, int(snapshot.get("included_count") or 0)),
            max(0, int(snapshot.get("omitted_count") or 0)),
            str(snapshot.get("policy_revision") or "")[:40],
        ),
    )
    for item in snapshot.get("items") or []:
        if not isinstance(item, Mapping):
            continue
        content = item.get("content")
        db.execute(
            "INSERT INTO context_snapshot_items"
            "(id,tenant_id,snapshot_id,item_ref,kind,label,status,reason_code,source_version,"
            "content_hash,estimated_tokens,bytes,chars,line_start,line_end,content,content_retained_until) "
            "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (
                _new_id(),
                tenant_id,
                snapshot_id,
                str(item.get("item_ref") or "")[:120],
                str(item.get("kind") or "retrieval")[:24],
                str(item.get("label") or "")[:200],
                str(item.get("status") or "included")[:16],
                str(item.get("reason_code") or "")[:48],
                str(item.get("source_version") or "")[:120],
                str(item.get("content_hash") or "")[:100],
                max(0, int(item.get("estimated_tokens") or 0)),
                max(0, int(item.get("bytes") or 0)),
                max(0, int(item.get("chars") or 0)),
                item.get("line_start"),
                item.get("line_end"),
                content if isinstance(content, str) and days > 0 else None,
                retained_until if isinstance(content, str) and days > 0 else None,
            ),
        )
    db.commit()
    return {
        "snapshot_id": snapshot_id,
        "phase": str(snapshot.get("phase") or "answer")[:24],
        "attempt": max(1, int(snapshot.get("attempt") or 1)),
        "coverage": str(snapshot.get("coverage") or "model_request")[:24],
        "estimated_input_tokens": max(0, int(snapshot.get("estimated_input_tokens") or 0)),
        "budget_tokens": max(0, int(snapshot.get("budget_tokens") or 0)),
        "estimate_method": str(snapshot.get("estimate_method") or "chars_per_model")[:40],
        "included_count": max(0, int(snapshot.get("included_count") or 0)),
        "omitted_count": max(0, int(snapshot.get("omitted_count") or 0)),
        "truncated": bool(snapshot.get("truncated")),
    }


def update_status(db, *, tenant_id: str, snapshot_id: str, status: str, usage: Mapping[str, Any] | None = None) -> None:
    """派发/响应状态回写；``usage`` 只存提供商返回的用量字段。"""
    if status not in _STATUS_VALUES:
        raise ValueError(f"unsupported snapshot status: {status}")
    db.execute(
        "UPDATE context_snapshots SET status=?, provider_usage=?, updated_at=now() "
        "WHERE tenant_id=? AND id=?",
        (status, json.dumps(usage, ensure_ascii=False) if usage else None, tenant_id, snapshot_id),
    )
    db.commit()


def list_snapshots(db, tenant_id: str, run_id: str) -> list[dict[str, Any]]:
    rows = db.execute(
        "SELECT id,phase,attempt,invocation_id,model,status,coverage,estimate_method,"
        "estimated_input_tokens,budget_tokens,context_window,max_output_tokens,truncated,"
        "included_count,omitted_count,provider_usage,created_at "
        "FROM context_snapshots WHERE tenant_id=? AND run_id=? ORDER BY created_at ASC",
        (tenant_id, run_id),
    ).fetchall()
    return [_snapshot_row(row) for row in rows]


def load_snapshot(db, tenant_id: str, run_id: str, snapshot_id: str) -> dict[str, Any] | None:
    row = db.execute(
        "SELECT id,phase,attempt,invocation_id,model,status,coverage,estimate_method,"
        "estimated_input_tokens,budget_tokens,context_window,max_output_tokens,truncated,"
        "included_count,omitted_count,provider_usage,created_at "
        "FROM context_snapshots WHERE tenant_id=? AND run_id=? AND id=?",
        (tenant_id, run_id, snapshot_id),
    ).fetchone()
    if not row:
        return None
    snapshot = _snapshot_row(row)
    snapshot["items"] = [
        _item_row(item)
        for item in db.execute(
            "SELECT id,item_ref,kind,label,status,reason_code,source_version,content_hash,"
            "estimated_tokens,bytes,chars,line_start,line_end,"
            "CASE WHEN content_retained_until IS NULL OR content_retained_until > now() "
            "THEN content ELSE NULL END AS content,created_at "
            "FROM context_snapshot_items WHERE tenant_id=? AND snapshot_id=? ORDER BY created_at ASC",
            (tenant_id, snapshot_id),
        ).fetchall()
    ]
    return snapshot


def load_snapshot_item(
    db,
    tenant_id: str,
    run_id: str,
    snapshot_id: str,
    item_id: str,
    *,
    offset: int = 0,
    limit: int = 0,
) -> dict[str, Any] | None:
    row = db.execute(
        "SELECT i.id,i.item_ref,i.kind,i.label,i.status,i.reason_code,i.source_version,"
        "i.content_hash,i.estimated_tokens,i.bytes,i.chars,i.line_start,i.line_end,"
        "CASE WHEN i.content_retained_until IS NULL OR i.content_retained_until > now() "
        "THEN i.content ELSE NULL END AS content,i.created_at "
        "FROM context_snapshot_items i JOIN context_snapshots s "
        "ON s.id=i.snapshot_id AND s.tenant_id=i.tenant_id "
        "WHERE i.tenant_id=? AND s.run_id=? AND i.snapshot_id=? AND i.id=?",
        (tenant_id, run_id, snapshot_id, item_id),
    ).fetchone()
    if not row:
        return None
    item = _item_row(row)
    content = item.get("content")
    if not isinstance(content, str):
        return item
    # 大正文按需分页：只切字符串，不改变字符计数含义。
    total = len(content)
    start = max(0, min(int(offset or 0), total))
    if limit and limit > 0:
        end = min(total, start + int(limit))
    else:
        end = total
    item["content"] = content[start:end]
    item["content_offset"] = start
    item["content_total_chars"] = total
    item["has_more"] = end < total
    return item


def purge_expired_contents(db, *, apply: bool = False) -> dict[str, int]:
    """清理到期快照正文，保留元信息与摘要。

    正文过期后仍可显示「谁、多少、为什么」，但不能恢复原文；因此这里只把
    ``content`` 置空，不删除行，也不改写 ``content_hash``。

    清理是跨租户的保留期任务：``scripts/purge_context_snapshots.py`` 用不带
    租户上下文的连接调用本函数，而 V152 给 ``context_snapshot_items`` 开了
    FORCE RLS，以 ipx_app 身份直接读写只能看到本租户的行（不带上下文时一行也
    看不到），清理会静默变成 0 行。因此这里不再自己拼 SQL，而是调用 V152 里的
    ``ipx_purge_expired_context_snapshot_contents``：它由迁移用户（Flyway 用的
    超级用户）持有并以 SECURITY DEFINER 执行，旁路 RLS，ipx_app 只有 EXECUTE
    权限。调用方带不带租户上下文结果一致。返回值语义不变：``expired`` 是到期
    正文行数，``purged`` 是本次真正置空的行数（``apply=False`` 时恒为 0）。
    """
    row = db.execute(
        "SELECT expired,purged FROM ipx_purge_expired_context_snapshot_contents(?)",
        (bool(apply),),
    ).fetchone()
    expired = int(row["expired"] or 0) if row else 0
    purged = int(row["purged"] or 0) if row else 0
    if apply:
        db.commit()
    return {"expired": expired, "purged": purged}


def _snapshot_row(row: Any) -> dict[str, Any]:
    usage = row["provider_usage"]
    return {
        "snapshot_id": str(row["id"]),
        "phase": row["phase"],
        "attempt": int(row["attempt"] or 1),
        "invocation_id": row["invocation_id"],
        "model": row["model"],
        "status": row["status"],
        "coverage": row["coverage"],
        "estimate_method": row["estimate_method"],
        "estimated_input_tokens": int(row["estimated_input_tokens"] or 0),
        "budget_tokens": int(row["budget_tokens"] or 0),
        "context_window": int(row["context_window"] or 0),
        "max_output_tokens": int(row["max_output_tokens"] or 0),
        "truncated": bool(row["truncated"]),
        "included_count": int(row["included_count"] or 0),
        "omitted_count": int(row["omitted_count"] or 0),
        "provider_usage": json.loads(usage) if isinstance(usage, str) else usage,
        "created_at": row["created_at"].isoformat() if hasattr(row["created_at"], "isoformat") else str(row["created_at"]),
    }


def _item_row(row: Any) -> dict[str, Any]:
    return {
        "item_id": str(row["id"]),
        "item_ref": row["item_ref"],
        "kind": row["kind"],
        "label": row["label"],
        "status": row["status"],
        "reason_code": row["reason_code"],
        "source_version": row["source_version"],
        "content_hash": row["content_hash"],
        "estimated_tokens": int(row["estimated_tokens"] or 0),
        "bytes": int(row["bytes"] or 0),
        "chars": int(row["chars"] or 0),
        "line_range": (
            {"start": int(row["line_start"]), "end": int(row["line_end"])}
            if row["line_start"] is not None and row["line_end"] is not None
            else None
        ),
        # content 为 None 表示仅保留元信息，UI 必须显示「内容已过期/未保留」。
        "content": row["content"],
    }
