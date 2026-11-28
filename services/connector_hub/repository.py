"""Connector Hub 持久化。

所有 JSONB 列读取后统一 ``json.loads``：连接层刻意把 JSON 文本原样返回，
避免驱动把 uuid/数值类型带进 API 响应。
"""
from __future__ import annotations

import json
import uuid
from datetime import UTC, datetime

from packages.connector_hub.models import SyncReport, SyncState


def _json(value, default):
    if value is None:
        return default
    if isinstance(value, (dict, list)):
        return value
    try:
        return json.loads(value)
    except (TypeError, ValueError):
        return default


def _source_row(row) -> dict:
    data = dict(row)
    data["config"] = _json(data.pop("config_json", None), {})
    data["state"] = _json(data.pop("state_json", None), {})
    return data


def _record_row(row) -> dict:
    data = dict(row)
    data["acl"] = _json(data.pop("acl_json", None), [])
    return data


def list_data_sources(db, tenant_id: str) -> list[dict]:
    rows = db.execute(
        "SELECT id,name,kind,config_json,knowledge_base_id,sync_mode,schedule,status,state_json,"
        "last_sync_at,last_error,created_by,created_at,updated_at "
        "FROM data_sources WHERE tenant_id=? ORDER BY created_at DESC",
        (tenant_id,),
    ).fetchall()
    return [_source_row(row) for row in rows]


def get_data_source(db, tenant_id: str, data_source_id: str) -> dict | None:
    row = db.execute(
        "SELECT id,name,kind,config_json,knowledge_base_id,sync_mode,schedule,status,state_json,"
        "last_sync_at,last_error,created_by,created_at,updated_at "
        "FROM data_sources WHERE id=? AND tenant_id=?",
        (data_source_id, tenant_id),
    ).fetchone()
    return _source_row(row) if row else None


def create_data_source(
    db,
    tenant_id: str,
    created_by: str,
    *,
    name: str,
    kind: str,
    config: dict,
    knowledge_base_id: str,
    sync_mode: str,
    schedule: str,
) -> dict:
    data_source_id = str(uuid.uuid4())
    db.execute(
        "INSERT INTO data_sources(id,tenant_id,name,kind,config_json,knowledge_base_id,sync_mode,schedule,created_by) "
        "VALUES(?,?,?,?,?,?,?,?,?)",
        (data_source_id, tenant_id, name, kind, config, knowledge_base_id, sync_mode, schedule, created_by),
    )
    db.commit()
    return get_data_source(db, tenant_id, data_source_id)


def update_data_source(db, tenant_id: str, data_source_id: str, **fields) -> dict | None:
    allowed = {"name", "config", "sync_mode", "schedule", "status"}
    assignments: list[str] = []
    values: list = []
    for key, value in fields.items():
        if key not in allowed or value is None:
            continue
        column = "config_json" if key == "config" else key
        assignments.append(f"{column}=?")
        values.append(value)
    if assignments:
        assignments.append("updated_at=now()")
        values.extend([data_source_id, tenant_id])
        db.execute(
            f"UPDATE data_sources SET {', '.join(assignments)} WHERE id=? AND tenant_id=?",
            tuple(values),
        )
        db.commit()
    return get_data_source(db, tenant_id, data_source_id)


def delete_data_source(db, tenant_id: str, data_source_id: str) -> bool:
    result = db.execute("DELETE FROM data_sources WHERE id=? AND tenant_id=?", (data_source_id, tenant_id))
    db.commit()
    return result.rowcount > 0


def load_state(db, tenant_id: str, data_source_id: str) -> SyncState:
    row = db.execute(
        "SELECT state_json FROM data_sources WHERE id=? AND tenant_id=?",
        (data_source_id, tenant_id),
    ).fetchone()
    return SyncState.from_dict(_json(row["state_json"], {}) if row else {})


def save_state(db, tenant_id: str, data_source_id: str, state: SyncState) -> None:
    db.execute(
        "UPDATE data_sources SET state_json=?, updated_at=now() WHERE id=? AND tenant_id=?",
        (state.to_dict(), data_source_id, tenant_id),
    )
    db.commit()


def start_run(db, tenant_id: str, data_source_id: str) -> str:
    run_id = str(uuid.uuid4())
    db.execute(
        "INSERT INTO data_source_sync_runs(id,tenant_id,data_source_id) VALUES(?,?,?)",
        (run_id, tenant_id, data_source_id),
    )
    db.commit()
    return run_id


def finish_run(db, tenant_id: str, run_id: str, status: str, report: SyncReport, error: str = "") -> None:
    db.execute(
        "UPDATE data_source_sync_runs SET status=?,discovered=?,added=?,modified=?,deleted=?,skipped=?,"
        "failed=?,duration_ms=?,error=?,finished_at=now() WHERE id=? AND tenant_id=?",
        (
            status, report.discovered, report.added, report.modified, report.deleted,
            report.skipped, report.failed, report.duration_ms, error[:2000], run_id, tenant_id,
        ),
    )
    db.commit()


def record_sync_result(db, tenant_id: str, data_source_id: str, status: str, error: str = "") -> None:
    db.execute(
        "UPDATE data_sources SET status=?,last_error=?,last_sync_at=now(),updated_at=now() "
        "WHERE id=? AND tenant_id=?",
        (status, error[:2000], data_source_id, tenant_id),
    )
    db.commit()


def list_runs(db, tenant_id: str, data_source_id: str, limit: int = 20) -> list[dict]:
    rows = db.execute(
        "SELECT id,status,discovered,added,modified,deleted,skipped,failed,duration_ms,error,started_at,finished_at "
        "FROM data_source_sync_runs WHERE tenant_id=? AND data_source_id=? ORDER BY started_at DESC LIMIT ?",
        (tenant_id, data_source_id, limit),
    ).fetchall()
    return [dict(row) for row in rows]


def upsert_record(
    db,
    tenant_id: str,
    data_source_id: str,
    *,
    external_id: str,
    document_id: str,
    checksum: str,
    size: int,
    modified_at: str,
    acl: list[dict],
) -> None:
    db.execute(
        "INSERT INTO data_source_records(tenant_id,data_source_id,external_id,document_id,checksum,size,modified_at,acl_json) "
        "VALUES(?,?,?,?,?,?,?,?) ON CONFLICT (data_source_id, external_id) DO UPDATE SET "
        "document_id=EXCLUDED.document_id, checksum=EXCLUDED.checksum, size=EXCLUDED.size, "
        "modified_at=EXCLUDED.modified_at, acl_json=EXCLUDED.acl_json, deleted_at=NULL, updated_at=now()",
        (tenant_id, data_source_id, external_id, document_id, checksum, size, modified_at or None, acl),
    )
    db.commit()


def mark_record_deleted(db, tenant_id: str, data_source_id: str, external_id: str) -> None:
    db.execute(
        "UPDATE data_source_records SET deleted_at=now(),updated_at=now() "
        "WHERE tenant_id=? AND data_source_id=? AND external_id=?",
        (tenant_id, data_source_id, external_id),
    )
    db.commit()


def list_records(db, tenant_id: str, data_source_id: str, limit: int = 100, include_deleted: bool = False) -> list[dict]:
    where = "tenant_id=? AND data_source_id=?"
    if not include_deleted:
        where += " AND deleted_at IS NULL"
    rows = db.execute(
        f"SELECT external_id,document_id,checksum,size,modified_at,acl_json,deleted_at,updated_at "
        f"FROM data_source_records WHERE {where} ORDER BY external_id LIMIT ?",
        (tenant_id, data_source_id, limit),
    ).fetchall()
    return [_record_row(row) for row in rows]


def record_document(db, tenant_id: str, data_source_id: str, external_id: str) -> dict | None:
    row = db.execute(
        "SELECT external_id,document_id,checksum,size,modified_at,acl_json,deleted_at "
        "FROM data_source_records WHERE tenant_id=? AND data_source_id=? AND external_id=?",
        (tenant_id, data_source_id, external_id),
    ).fetchone()
    return _record_row(row) if row else None


def utcnow() -> str:
    return datetime.now(UTC).isoformat()
