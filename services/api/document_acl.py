"""文档级 ACL 过滤。

Connector Hub 把源系统权限写入 ``data_source_records.acl_json``。这里在检索结果
进入 LLM 之前做一次过滤，避免「先泄露给模型、再隐藏给用户」。

规则：
- 没有任何 data source 记录的文档（人工上传）保持租户内可见；
- 记录存在但 ACL 为空 → 视为公开；
- ACL 非空时，用户 id 命中 ``user`` 条目，或用户的角色名/部门名/部门 id
  命中 ``group`` 条目，才可见；
- 没有用户身份（内部服务调用）时，非空 ACL 文档一律不可见。
"""
from __future__ import annotations

import json
from typing import Iterable

from packages.connector_hub.models import AclEntry


def _acl(value) -> list[dict]:
    if isinstance(value, list):
        return value
    if isinstance(value, str):
        try:
            parsed = json.loads(value)
        except ValueError:
            return []
        return parsed if isinstance(parsed, list) else []
    return []


def _matches_group(db, tenant_id: str, user_id: str, group: str) -> bool:
    row = db.execute(
        "SELECT 1 FROM user_roles ur JOIN roles r ON r.id=ur.role_id AND r.tenant_id=ur.tenant_id "
        "WHERE ur.tenant_id=? AND ur.user_id=? AND (r.name=? OR r.id::text=?) "
        "UNION ALL "
        "SELECT 1 FROM department_members dm JOIN departments d ON d.id=dm.department_id AND d.tenant_id=dm.tenant_id "
        "WHERE dm.tenant_id=? AND dm.user_id=? AND (d.name=? OR d.id::text=?) LIMIT 1",
        (tenant_id, user_id, group, group, tenant_id, user_id, group, group),
    ).fetchone()
    return row is not None


def _entry_matches(db, tenant_id: str, user_id: str | None, entry: dict) -> bool:
    if not isinstance(entry, dict):
        return False
    subject_id = str(entry.get("subject_id") or "")
    if not subject_id:
        return False
    if entry.get("subject_type") == "user":
        return bool(user_id) and subject_id == user_id
    if entry.get("subject_type") == "group":
        return bool(user_id) and _matches_group(db, tenant_id, user_id, subject_id)
    return False


def visible_document_ids(db, tenant_id: str, user_id: str | None, document_ids: Iterable[str]) -> set[str]:
    ids = [str(item) for item in document_ids if item]
    if not ids:
        return set()
    placeholders = ",".join("?" for _ in ids)
    explicit_rows = db.execute(
        f"SELECT document_id, subject_type, subject_id, permission FROM document_acl "
        f"WHERE tenant_id=? AND document_id IN ({placeholders})",
        (tenant_id, *ids),
    ).fetchall()
    explicit: dict[str, list[dict]] = {}
    for row in explicit_rows:
        explicit.setdefault(str(row["document_id"]), []).append(dict(row))

    rows = db.execute(
        f"SELECT document_id, acl_json FROM data_source_records "
        f"WHERE tenant_id=? AND deleted_at IS NULL AND document_id IN ({placeholders})",
        (tenant_id, *ids),
    ).fetchall()
    acl_by_document: dict[str, list[list[dict]]] = {}
    for row in rows:
        document_id = str(row["document_id"])
        acl_by_document.setdefault(document_id, []).append(_acl(row["acl_json"]))

    visible: set[str] = set()
    for document_id in ids:
        entries = explicit.get(document_id)
        if entries is not None:
            if any(_entry_matches(db, tenant_id, user_id, entry) for entry in entries):
                visible.add(document_id)
            continue
        acls = acl_by_document.get(document_id)
        if not acls:
            visible.add(document_id)
            continue
        if any(not acl for acl in acls):
            visible.add(document_id)
            continue
        if any(_entry_matches(db, tenant_id, user_id, entry) for acl in acls for entry in acl):
            visible.add(document_id)
    return visible


def replace_document_acl(db, tenant_id: str, document_id: str, entries: list[AclEntry]) -> None:
    """Replace the explicit ACL of one document; empty means tenant-visible."""
    db.execute("DELETE FROM document_acl WHERE tenant_id=? AND document_id=?", (tenant_id, document_id))
    for entry in entries:
        db.execute(
            "INSERT INTO document_acl(tenant_id,document_id,subject_type,subject_id,permission) "
            "VALUES(?,?,?,?,?) ON CONFLICT DO NOTHING",
            (tenant_id, document_id, entry.subject_type, entry.subject_id, entry.permission),
        )
    db.commit()


def document_acl_entries(db, tenant_id: str, document_id: str) -> list[AclEntry]:
    rows = db.execute(
        "SELECT subject_type, subject_id, permission FROM document_acl "
        "WHERE tenant_id=? AND document_id=? ORDER BY subject_type, subject_id",
        (tenant_id, document_id),
    ).fetchall()
    return [AclEntry(row["subject_type"], row["subject_id"], row["permission"]) for row in rows]


def filter_visible_hits(db, tenant_id: str, user_id: str | None, hits: list[dict]) -> list[dict]:
    """保持原顺序，只保留当前用户可读的片段。"""
    if not hits:
        return hits
    try:
        visible = visible_document_ids(db, tenant_id, user_id, {hit.get("document_id") for hit in hits})
    except Exception:
        # ACL 查询失败时宁可少返回，也不要把未授权内容交给模型。
        return []
    return [hit for hit in hits if str(hit.get("document_id", "")) in visible]
