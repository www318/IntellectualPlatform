"""多 Agent 协作的持久化（docs/project.md §7.4）。

API 可能是多副本（``make scale-api`` 会起三个），所以协作状态不能放在进程
内存里。写入用 ``WHERE version = ?`` 做乐观并发：并发的两个请求里只有一个
能成功，另一个收到 ``CollaborationConflict``，由路由层翻译成 409 让客户端
重读——这比「后写覆盖先写」安全得多。
"""
from __future__ import annotations

import json

from services.team import CollaborationRun

_COLUMNS = (
    "id, tenant_id, objective, status, revision, max_revisions, "
    "tasks_json, messages_json, shared_json, version, created_by, created_at, updated_at"
)


class CollaborationConflict(RuntimeError):
    """同一协作运行被并发修改。"""


class CollaborationNotFound(LookupError):
    pass


def create_run(db, run: CollaborationRun, *, created_by: str | None = None) -> int:
    payload = run.to_dict()
    db.execute(
        "INSERT INTO collaboration_runs"
        "(id,tenant_id,objective,status,revision,max_revisions,tasks_json,messages_json,shared_json,created_by) "
        "VALUES(?,?,?,?,?,?,?,?,?,?)",
        (
            run.run_id,
            run.tenant_id,
            run.objective,
            run.status.value,
            run.revision,
            run.max_revisions,
            json.dumps(payload["tasks"], ensure_ascii=False, sort_keys=True),
            json.dumps(payload["messages"], ensure_ascii=False),
            json.dumps(payload["shared"], ensure_ascii=False),
            created_by,
        ),
    )
    return 0


def load_run(db, tenant_id: str, run_id: str) -> tuple[CollaborationRun, int]:
    row = db.execute(
        f"SELECT {_COLUMNS} FROM collaboration_runs WHERE id=? AND tenant_id=?",
        (run_id, tenant_id),
    ).fetchone()
    if row is None:
        raise CollaborationNotFound(f"collaboration run {run_id} not found")
    payload = {
        "run_id": str(row["id"]),
        "tenant_id": str(row["tenant_id"]),
        "objective": row["objective"],
        "status": row["status"],
        "revision": int(row["revision"]),
        "max_revisions": int(row["max_revisions"]),
        "tasks": _as_json(row["tasks_json"]),
        "messages": _as_json(row["messages_json"]),
        "shared": _as_json(row["shared_json"]),
    }
    return CollaborationRun.from_dict(payload), int(row["version"])


def save_run(db, run: CollaborationRun, *, expected_version: int) -> int:
    payload = run.to_dict()
    row = db.execute(
        "UPDATE collaboration_runs SET objective=?,status=?,revision=?,max_revisions=?,"
        "tasks_json=?,messages_json=?,shared_json=?,version=version+1,updated_at=now() "
        "WHERE id=? AND tenant_id=? AND version=? RETURNING version",
        (
            run.objective,
            run.status.value,
            run.revision,
            run.max_revisions,
            json.dumps(payload["tasks"], ensure_ascii=False, sort_keys=True),
            json.dumps(payload["messages"], ensure_ascii=False),
            json.dumps(payload["shared"], ensure_ascii=False),
            run.run_id,
            run.tenant_id,
            expected_version,
        ),
    ).fetchone()
    if row is None:
        raise CollaborationConflict(
            f"collaboration run {run.run_id} was modified concurrently; reload and retry"
        )
    return int(row["version"])


def upsert_snapshot(db, run: CollaborationRun, *, version: int) -> None:
    """工作流专用写路径。

    Temporal 模式里工作流是唯一写入者，所以不做乐观并发校验——快照直接覆盖，
    ``version`` 由工作流单调递增。HTTP 只有在数据库模式（没有工作流）时才用
    ``save_run`` 的 version 比较。
    """
    payload = run.to_dict()
    db.execute(
        "INSERT INTO collaboration_runs"
        "(id,tenant_id,objective,status,revision,max_revisions,tasks_json,messages_json,shared_json,version) "
        "VALUES(?,?,?,?,?,?,?,?,?,?) "
        "ON CONFLICT (id) DO UPDATE SET "
        "objective=EXCLUDED.objective,status=EXCLUDED.status,revision=EXCLUDED.revision,"
        "max_revisions=EXCLUDED.max_revisions,tasks_json=EXCLUDED.tasks_json,"
        "messages_json=EXCLUDED.messages_json,shared_json=EXCLUDED.shared_json,"
        "version=EXCLUDED.version,updated_at=now()",
        (
            run.run_id,
            run.tenant_id,
            run.objective,
            run.status.value,
            run.revision,
            run.max_revisions,
            json.dumps(payload["tasks"], ensure_ascii=False, sort_keys=True),
            json.dumps(payload["messages"], ensure_ascii=False),
            json.dumps(payload["shared"], ensure_ascii=False),
            version,
        ),
    )


def register_temporal_workflow(db, run: CollaborationRun, *, created_by: str | None,
                               workflow_id: str) -> None:
    """Persist the aggregate and deterministic Temporal identity before dispatch.

    This makes API retries and operational inspection independent of an in-memory
    request. The first snapshot Activity upserts the same aggregate and preserves
    these lifecycle columns.
    """
    payload = run.to_dict()
    db.execute(
        "INSERT INTO collaboration_runs"
        "(id,tenant_id,objective,status,revision,max_revisions,tasks_json,messages_json,"
        "shared_json,version,created_by,temporal_workflow_id,temporal_status) "
        "VALUES(?,?,?,?,?,?,?,?,?,0,?,?,'STARTING')",
        (run.run_id, run.tenant_id, run.objective, run.status.value, run.revision,
         run.max_revisions, json.dumps(payload["tasks"], ensure_ascii=False, sort_keys=True),
         json.dumps(payload["messages"], ensure_ascii=False),
         json.dumps(payload["shared"], ensure_ascii=False), created_by, workflow_id),
    )


def set_temporal_lifecycle(db, tenant_id: str, run_id: str, workflow_id: str, status: str,
                           *, error: str | None = None) -> bool:
    """Advance Temporal lifecycle without allowing stale callers to replace a terminal state."""
    if status not in {"RUNNING", "COMPLETED", "FAILED", "CANCELLED", "START_FAILED", "START_UNKNOWN"}:
        raise ValueError(f"invalid Temporal lifecycle status: {status}")
    row = db.execute(
        "UPDATE collaboration_runs SET temporal_status=?,"
        "temporal_started_at=CASE WHEN ?='RUNNING' THEN COALESCE(temporal_started_at,now()) "
        "ELSE temporal_started_at END,"
        "temporal_closed_at=CASE WHEN ? IN ('COMPLETED','FAILED','CANCELLED','START_FAILED') "
        "THEN COALESCE(temporal_closed_at,now()) ELSE temporal_closed_at END,"
        "temporal_error=?,updated_at=now() WHERE id=? AND tenant_id=? AND temporal_workflow_id=? "
        "AND (temporal_status IN ('STARTING','RUNNING') OR temporal_status=?) RETURNING id",
        (status, status, status, error, run_id, tenant_id, workflow_id, status),
    ).fetchone()
    return row is not None


def temporal_metadata(db, tenant_id: str, run_id: str) -> dict | None:
    row = db.execute(
        "SELECT temporal_workflow_id,temporal_status,temporal_started_at,"
        "temporal_closed_at,temporal_error FROM collaboration_runs WHERE id=? AND tenant_id=?",
        (run_id, tenant_id),
    ).fetchone()
    if row is None:
        return None
    return {
        "workflow_id": row["temporal_workflow_id"],
        "workflow_status": row["temporal_status"],
        "workflow_started_at": _iso(row["temporal_started_at"]),
        "workflow_closed_at": _iso(row["temporal_closed_at"]),
        "workflow_error": row["temporal_error"],
    }


def list_runs(db, tenant_id: str, *, limit: int = 50) -> list[dict]:
    rows = db.execute(
        "SELECT id,objective,status,revision,max_revisions,version,created_at,updated_at,"
        "temporal_workflow_id,temporal_status,temporal_started_at,temporal_closed_at "
        "FROM collaboration_runs WHERE tenant_id=? ORDER BY created_at DESC LIMIT ?",
        (tenant_id, limit),
    ).fetchall()
    return [
        {
            "id": str(row["id"]),
            "objective": row["objective"],
            "status": row["status"],
            "revision": int(row["revision"]),
            "max_revisions": int(row["max_revisions"]),
            "version": int(row["version"]),
            "created_at": row["created_at"].isoformat() if hasattr(row["created_at"], "isoformat") else row["created_at"],
            "updated_at": row["updated_at"].isoformat() if hasattr(row["updated_at"], "isoformat") else row["updated_at"],
            "workflow_id": row["temporal_workflow_id"],
            "workflow_status": row["temporal_status"],
            "workflow_started_at": _iso(row["temporal_started_at"]),
            "workflow_closed_at": _iso(row["temporal_closed_at"]),
        }
        for row in rows
    ]


def _as_json(value) -> dict | list:
    if isinstance(value, (dict, list)):
        return value
    return json.loads(value or "{}")


def _iso(value):
    return value.isoformat() if hasattr(value, "isoformat") else value
