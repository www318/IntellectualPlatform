"""KG-13-03 Provenance 的 SQL 读写（不含业务判断）。"""
from __future__ import annotations

import uuid
from typing import Any

PROVENANCE_COLUMNS = (
    "id,tenant_id,memory_id,source_type,source_id,source_version,relation_type,"
    "extraction_method,extraction_run_id,excerpt,status,created_by,created_at,"
    "updated_at,superseded_by"
)
_UPDATABLE = {"status", "superseded_by", "excerpt", "source_version", "updated_at"}


def _join(values: Any) -> str:
    return ",".join(sorted({str(value) for value in values if value}))


def find_active(db, tenant_id: str, memory_id: str, source_type: str, source_id: str):
    return db.execute(
        f"SELECT {PROVENANCE_COLUMNS} FROM memory_provenance "
        "WHERE tenant_id=? AND memory_id=? AND source_type=? AND source_id=? "
        "AND status='ACTIVE'",
        (tenant_id, memory_id, source_type, source_id),
    ).fetchone()


def fetch_provenance(db, tenant_id: str, provenance_id: str):
    return db.execute(
        f"SELECT {PROVENANCE_COLUMNS} FROM memory_provenance WHERE tenant_id=? AND id=?",
        (tenant_id, provenance_id),
    ).fetchone()


def insert_provenance(
    db,
    tenant_id: str,
    *,
    memory_id: str,
    source_type: str,
    source_id: str,
    source_version: int | None,
    relation_type: str,
    extraction_method: str,
    extraction_run_id: str | None,
    excerpt: str,
    created_by: str | None,
):
    provenance_id = str(uuid.uuid4())
    db.execute(
        "INSERT INTO memory_provenance"
        "(id,tenant_id,memory_id,source_type,source_id,source_version,relation_type,"
        "extraction_method,extraction_run_id,excerpt,status,created_by) "
        "VALUES(?,?,?,?,?,?,?,?,?,?,'ACTIVE',?)",
        (
            provenance_id, tenant_id, memory_id, source_type, source_id, source_version,
            relation_type, extraction_method, extraction_run_id, excerpt, created_by,
        ),
    )
    return fetch_provenance(db, tenant_id, provenance_id)


def update_provenance(db, tenant_id: str, provenance_id: str, **columns: Any):
    updates = {key: value for key, value in columns.items() if key in _UPDATABLE}
    if not updates:
        return fetch_provenance(db, tenant_id, provenance_id)
    assignments = ",".join(f"{key}=?" for key in updates)
    db.execute(
        f"UPDATE memory_provenance SET {assignments} WHERE tenant_id=? AND id=?",
        (*updates.values(), tenant_id, provenance_id),
    )
    return fetch_provenance(db, tenant_id, provenance_id)


def list_by_memory(db, tenant_id: str, memory_id: str) -> list[dict]:
    rows = db.execute(
        f"SELECT {PROVENANCE_COLUMNS} FROM memory_provenance "
        "WHERE tenant_id=? AND memory_id=? ORDER BY created_at DESC, id",
        (tenant_id, memory_id),
    ).fetchall()
    return [dict(row) for row in rows]


def list_by_memory_ids(db, tenant_id: str, memory_ids: Any) -> list[dict]:
    ids = _join(memory_ids)
    if not ids:
        return []
    rows = db.execute(
        f"SELECT {PROVENANCE_COLUMNS} FROM memory_provenance "
        "WHERE tenant_id=? AND memory_id = ANY(string_to_array(?, ',')::uuid[]) "
        "ORDER BY created_at DESC, id",
        (tenant_id, ids),
    ).fetchall()
    return [dict(row) for row in rows]
