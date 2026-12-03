"""协作任务的持久化执行队列（docs/specs/ipx-collaboration-durable-worker）。

执行记录与协作快照分开存：快照是聚合的权威状态，执行记录是可认领的工作项。
认领用 ``FOR UPDATE SKIP LOCKED``，租约 + ``lease_generation`` 提供 fencing，
避免两个 Worker 同时执行同一个任务，或被接管的旧 Worker 覆盖结果。

所有函数只操作传入连接、不自行 commit，调用方负责把「执行记录 + 协作快照 +
审计」放在同一个事务里提交。
"""
from __future__ import annotations

import hashlib
import json
import uuid
from typing import Any

from services.api.audit_log import record_event

QUEUED = "QUEUED"
CLAIMED = "CLAIMED"
RUNNING = "RUNNING"
SUCCEEDED = "SUCCEEDED"
FAILED = "FAILED"
UNCERTAIN = "UNCERTAIN"

ACTIVE_STATUSES = (CLAIMED, RUNNING)


def idempotency_key(tenant_id: str, run_id: str, task_id: str, attempt: int) -> str:
    raw = f"{tenant_id}:{run_id}:{task_id}:{attempt}"
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def enqueue(db, tenant_id: str, run_id: str, task_id: str, attempt: int = 1,
            *, requested_by: str | None = None) -> str | None:
    """写入一条待执行记录；重复入队返回 ``None``，不产生第二行。"""
    execution_id = str(uuid.uuid4())
    row = db.execute(
        "INSERT INTO collaboration_task_executions"
        "(id,tenant_id,run_id,task_id,attempt,status,idempotency_key,requested_by) "
        "VALUES(?,?,?,?,?,'QUEUED',?,?) ON CONFLICT DO NOTHING RETURNING id",
        (execution_id, tenant_id, run_id, task_id, attempt,
         idempotency_key(tenant_id, run_id, task_id, attempt), requested_by),
    ).fetchone()
    return str(row["id"]) if row else None


def claim_next(db, tenant_id: str, *, owner: str, lease_seconds: int = 120) -> dict[str, Any] | None:
    """认领一条 QUEUED 记录；没有可认领项时返回 ``None``。"""
    row = db.execute(
        "UPDATE collaboration_task_executions SET "
        "status='CLAIMED',claim_owner=?,"
        "lease_expires_at=now()+(CAST(? AS double precision) * interval '1 second'),"
        "lease_generation=lease_generation+1,updated_at=now() "
        "WHERE id=("
        "  SELECT id FROM collaboration_task_executions "
        "  WHERE tenant_id=? AND status='QUEUED' "
        "  ORDER BY created_at LIMIT 1 FOR UPDATE SKIP LOCKED"
        ") RETURNING *",
        (owner, max(1, int(lease_seconds)), tenant_id),
    ).fetchone()
    return _execution(row) if row else None


def expire_stale(db, tenant_id: str) -> list[dict[str, Any]]:
    """处理租约过期的执行。

    返回被标记为 ``UNCERTAIN`` 的记录；调用方据此把协作任务标记失败。
    ``child_run_id`` 为空说明 Agent 尚未开始，重跑是安全的。
    """
    rows = db.execute(
        "SELECT * FROM collaboration_task_executions "
        "WHERE tenant_id=? AND status IN ('CLAIMED','RUNNING') "
        "AND lease_expires_at IS NOT NULL AND lease_expires_at < now() "
        "FOR UPDATE SKIP LOCKED",
        (tenant_id,),
    ).fetchall()
    uncertain: list[dict[str, Any]] = []
    for row in rows:
        if row["child_run_id"] is None:
            db.execute(
                "UPDATE collaboration_task_executions SET status='QUEUED',claim_owner=NULL,"
                "lease_expires_at=NULL,updated_at=now() WHERE id=?",
                (row["id"],),
            )
            continue
        message = "Worker lost after the Agent run started; result is unknown"
        db.execute(
            "UPDATE collaboration_task_executions SET status='UNCERTAIN',finished_at=now(),"
            "error=?,updated_at=now() WHERE id=?",
            (message, row["id"]),
        )
        item = _execution(row)
        item.update({"status": UNCERTAIN, "error": message})
        uncertain.append(item)
    return uncertain


def mark_running(db, execution_id: str, *, owner: str, generation: int,
                 child_run_id: str) -> bool:
    row = db.execute(
        "UPDATE collaboration_task_executions SET status='RUNNING',child_run_id=?,"
        "started_at=COALESCE(started_at,now()),updated_at=now() "
        "WHERE id=? AND claim_owner=? AND lease_generation=? "
        "AND status IN ('CLAIMED','RUNNING') RETURNING id",
        (child_run_id, execution_id, owner, int(generation)),
    ).fetchone()
    return row is not None


def heartbeat(db, execution_id: str, *, owner: str, generation: int,
              lease_seconds: int = 120) -> bool:
    row = db.execute(
        "UPDATE collaboration_task_executions SET "
        "lease_expires_at=now()+(CAST(? AS double precision) * interval '1 second'),updated_at=now() "
        "WHERE id=? AND claim_owner=? AND lease_generation=? "
        "AND status IN ('CLAIMED','RUNNING') RETURNING id",
        (max(1, int(lease_seconds)), execution_id, owner, int(generation)),
    ).fetchone()
    return row is not None


def finish(db, execution_id: str, *, owner: str, generation: int, status: str,
           result: Any = None, error: str = "") -> bool:
    if status not in {SUCCEEDED, FAILED, UNCERTAIN}:
        raise ValueError(f"unknown terminal execution status: {status}")
    row = db.execute(
        "UPDATE collaboration_task_executions SET status=?,result_json=?,error=?,"
        "finished_at=now(),updated_at=now() "
        "WHERE id=? AND claim_owner=? AND lease_generation=? "
        "AND status IN ('CLAIMED','RUNNING') RETURNING id",
        (status, json.dumps(result, ensure_ascii=False) if result is not None else None,
         error[:2000], execution_id, owner, int(generation)),
    ).fetchone()
    return row is not None


def list_for_run(db, tenant_id: str, run_id: str) -> list[dict[str, Any]]:
    rows = db.execute(
        "SELECT id,run_id,task_id,attempt,status,child_run_id,result_json,error,"
        "reconcile_version,reconciled_by,reconciled_at,reconcile_note,last_checked_at,"
        "started_at,finished_at,created_at "
        "FROM collaboration_task_executions WHERE tenant_id=? AND run_id=? "
        "ORDER BY created_at,attempt",
        (tenant_id, run_id),
    ).fetchall()
    return [_execution(row) for row in rows]


def get(db, execution_id: str, tenant_id: str) -> dict[str, Any] | None:
    row = db.execute(
        "SELECT * FROM collaboration_task_executions WHERE id=? AND tenant_id=?",
        (execution_id, tenant_id),
    ).fetchone()
    return _execution(row) if row else None


def touch_check(db, execution_id: str, tenant_id: str, *, expected_version: int,
                note: str, actor: str | None) -> bool:
    """记录一次人工检查；``reconcile_version`` 递增，旧页面提交会被拒绝。"""
    row = db.execute(
        "UPDATE collaboration_task_executions SET "
        "last_checked_at=now(),reconcile_note=?,reconciled_by=?,"
        "reconcile_version=reconcile_version+1,updated_at=now() "
        "WHERE id=? AND tenant_id=? AND status='UNCERTAIN' AND reconcile_version=? "
        "RETURNING id",
        (note[:2000], actor, execution_id, tenant_id, int(expected_version)),
    ).fetchone()
    return row is not None


def resolve(db, execution_id: str, tenant_id: str, *, expected_version: int,
            status: str, result: Any, error: str, note: str, actor: str | None) -> bool:
    """把人工核实的结论写回执行记录，fencing 条件为 ``reconcile_version``。"""
    if status not in {SUCCEEDED, FAILED}:
        raise ValueError(f"reconciliation cannot set status {status}")
    row = db.execute(
        "UPDATE collaboration_task_executions SET "
        "status=?,result_json=?,error=?,last_checked_at=now(),"
        "reconciled_by=?,reconciled_at=now(),reconcile_note=?,"
        "reconcile_version=reconcile_version+1,updated_at=now() "
        "WHERE id=? AND tenant_id=? AND status='UNCERTAIN' AND reconcile_version=? "
        "RETURNING id",
        (status, json.dumps(result, ensure_ascii=False) if result is not None else None,
         error[:2000], actor, note[:2000], execution_id, tenant_id, int(expected_version)),
    ).fetchone()
    return row is not None


def advance_ready(db, tenant_id: str, run, user_id: str | None) -> None:
    """任务成功后，把依赖已满足且已分配的后续任务启动并入队。"""
    for task in run.ready_tasks():
        if task.status != "ASSIGNED":
            continue
        try:
            run.start(task.spec.task_id)
        except ValueError:
            continue
        enqueue(db, tenant_id, run.run_id, task.spec.task_id, task.attempts + 1,
                requested_by=user_id)
        record_event(
            db, tenant_id=tenant_id, user_id=user_id, action="collaboration.task.start",
            resource_type="collaboration_run", resource_id=run.run_id,
            details={"task_id": task.spec.task_id},
        )


def _execution(row) -> dict[str, Any]:
    item = dict(row)
    result = item.pop("result_json", None)
    if isinstance(result, str):
        try:
            result = json.loads(result)
        except ValueError:
            pass
    item["result"] = result
    for key in ("id", "run_id", "child_run_id", "reconciled_by"):
        item[key] = str(item[key]) if item.get(key) is not None else None
    for key in ("started_at", "finished_at", "created_at", "reconciled_at", "last_checked_at"):
        value = item.get(key)
        item[key] = value.isoformat() if hasattr(value, "isoformat") else value
    return item
