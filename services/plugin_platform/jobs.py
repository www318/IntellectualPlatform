"""插件安装任务队列（PLG-03）。

租约式 job：入队幂等（``UNIQUE(tenant_id, idempotency_key)``），认领用
``FOR UPDATE SKIP LOCKED``，worker 崩溃后租约过期可被重新认领；失败按
指数退避重排，超过 ``max_attempts`` 终态失败。风格对齐
``services/ingestion_worker/jobs.py`` 与 ``outbox_relay`` 的 lease 语义。
"""
from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any, Mapping

ACTIONS = frozenset({"install", "upgrade", "uninstall", "start", "stop", "restart"})
STATUSES = frozenset({"queued", "running", "succeeded", "failed", "cancelled"})

DEFAULT_LEASE_SECONDS = 30


class JobError(RuntimeError):
    """job 操作非法。"""


@dataclass(slots=True)
class InstallJob:
    id: str
    tenant_id: str
    plugin_id: str
    version_id: str | None
    action: str
    status: str
    attempts: int
    max_attempts: int
    progress: dict[str, Any] = field(default_factory=dict)
    error: str = ""
    idempotency_key: str = ""
    created_at: Any = None

    @classmethod
    def from_row(cls, row) -> "InstallJob":
        progress = row["progress"]
        if isinstance(progress, str):
            import json

            progress = json.loads(progress or "{}")
        return cls(
            id=str(row["id"]),
            tenant_id=str(row["tenant_id"]),
            plugin_id=str(row["plugin_id"]),
            version_id=str(row["version_id"]) if row["version_id"] else None,
            action=row["action"],
            status=row["status"],
            attempts=int(row["attempts"]),
            max_attempts=int(row["max_attempts"]),
            progress=dict(progress or {}),
            error=row["error"] or "",
            idempotency_key=row["idempotency_key"],
            created_at=row["created_at"],
        )


def enqueue_job(
    db, *,
    tenant_id: str,
    plugin_id: str,
    version_id: str | None,
    action: str,
    idempotency_key: str,
    requested_by: str | None = None,
    max_attempts: int = 3,
) -> tuple[InstallJob, bool]:
    """入队一个任务；返回 (job, created)。同键重复提交返回已有 job（幂等）。"""
    if action not in ACTIONS:
        raise JobError(f"unsupported action: {action}")
    if not idempotency_key:
        raise JobError("idempotency_key is required")
    existing = db.execute(
        "SELECT * FROM plugin_install_jobs "
        "WHERE tenant_id=? AND idempotency_key=?",
        (tenant_id, idempotency_key),
    ).fetchone()
    if existing:
        return InstallJob.from_row(existing), False
    job_id = str(uuid.uuid4())
    db.execute(
        "INSERT INTO plugin_install_jobs"
        "(id,tenant_id,plugin_id,version_id,action,status,idempotency_key,requested_by,max_attempts) "
        "VALUES(?,?,?,?,?,'queued',?,?,?)",
        (job_id, tenant_id, plugin_id, version_id, action,
         idempotency_key, requested_by, max_attempts),
    )
    row = db.execute(
        "SELECT * FROM plugin_install_jobs WHERE id=? AND tenant_id=?",
        (job_id, tenant_id),
    ).fetchone()
    return InstallJob.from_row(row), True


def claim_job(
    db, *, tenant_id: str, worker_id: str,
    lease_seconds: int = DEFAULT_LEASE_SECONDS,
) -> InstallJob | None:
    """认领一个到期的 queued 任务；租约内其他 worker 认领不到。

    RLS 要求连接带租户上下文，因此 worker 逐租户轮询（见 worker.py）。
    """
    now = datetime.now(UTC)
    row = db.execute(
        "SELECT * FROM plugin_install_jobs "
        "WHERE tenant_id=? AND ("
        "  (status='queued' AND (lease_until IS NULL OR lease_until <= ?)) "
        "  OR (status='running' AND lease_until IS NOT NULL AND lease_until <= ?)"
        ") "
        "ORDER BY created_at "
        "FOR UPDATE SKIP LOCKED "
        "LIMIT 1",
        (tenant_id, now, now),
    ).fetchone()
    if not row:
        return None
    lease_until = now + timedelta(seconds=lease_seconds)
    updated = db.execute(
        "UPDATE plugin_install_jobs "
        "SET status='running', worker_id=?, lease_until=?, attempts=attempts+1, "
        "    updated_at=now() "
        "WHERE id=? AND (status='queued' OR "
        "  (status='running' AND lease_until IS NOT NULL AND lease_until <= ?)) "
        "RETURNING *",
        (worker_id, lease_until, row["id"], now),
    ).fetchone()
    db.commit()
    return InstallJob.from_row(updated) if updated else None


def update_progress(db, job_id: str, *, tenant_id: str,
                    progress: Mapping[str, Any]) -> None:
    import json

    db.execute(
        "UPDATE plugin_install_jobs SET progress=?, updated_at=now() "
        "WHERE id=? AND tenant_id=?",
        (json.dumps(dict(progress), ensure_ascii=False), job_id, tenant_id),
    )
    db.commit()


def complete_job(db, job_id: str, *, tenant_id: str,
                 result: Mapping[str, Any] | None = None) -> None:
    import json

    payload = dict(result or {})
    db.execute(
        "UPDATE plugin_install_jobs "
        "SET status='succeeded', progress=?, error='', lease_until=NULL, "
        "    worker_id=NULL, updated_at=now() "
        "WHERE id=? AND tenant_id=?",
        (json.dumps(payload, ensure_ascii=False), job_id, tenant_id),
    )
    db.commit()


def fail_job(
    db, job_id: str, *, tenant_id: str, error: str, retryable: bool = True,
) -> str:
    """失败：可重试且未达上限则退回 queued（带租约作为退避），否则终态 failed。"""
    row = db.execute(
        "SELECT attempts, max_attempts FROM plugin_install_jobs "
        "WHERE id=? AND tenant_id=?",
        (job_id, tenant_id),
    ).fetchone()
    if not row:
        raise JobError("job not found")
    attempts, max_attempts = int(row["attempts"]), int(row["max_attempts"])
    if retryable and attempts < max_attempts:
        backoff = min(2 ** attempts * 2, 300)
        db.execute(
            "UPDATE plugin_install_jobs "
            "SET status='queued', error=?, lease_until=?, worker_id=NULL, "
            "    updated_at=now() "
            "WHERE id=? AND tenant_id=?",
            (error[:1000], datetime.now(UTC) + timedelta(seconds=backoff),
             job_id, tenant_id),
        )
        db.commit()
        return "queued"
    db.execute(
        "UPDATE plugin_install_jobs "
        "SET status='failed', error=?, lease_until=NULL, worker_id=NULL, "
        "    updated_at=now() "
        "WHERE id=? AND tenant_id=?",
        (error[:1000], job_id, tenant_id),
    )
    db.commit()
    return "failed"


def cancel_job(db, job_id: str, *, tenant_id: str) -> bool:
    result = db.execute(
        "UPDATE plugin_install_jobs SET status='cancelled', lease_until=NULL, "
        "    worker_id=NULL, updated_at=now() "
        "WHERE id=? AND tenant_id=? AND status='queued'",
        (job_id, tenant_id),
    )
    db.commit()
    return result.rowcount > 0


def get_job(db, tenant_id: str, job_id: str) -> InstallJob | None:
    row = db.execute(
        "SELECT * FROM plugin_install_jobs WHERE id=? AND tenant_id=?",
        (job_id, tenant_id),
    ).fetchone()
    return InstallJob.from_row(row) if row else None


def list_jobs(
    db, tenant_id: str, plugin_id: str | None = None, *, limit: int = 20,
) -> list[InstallJob]:
    if plugin_id:
        rows = db.execute(
            "SELECT * FROM plugin_install_jobs "
            "WHERE tenant_id=? AND plugin_id=? ORDER BY created_at DESC LIMIT ?",
            (tenant_id, plugin_id, limit),
        ).fetchall()
    else:
        rows = db.execute(
            "SELECT * FROM plugin_install_jobs WHERE tenant_id=? "
            "ORDER BY created_at DESC LIMIT ?",
            (tenant_id, limit),
        ).fetchall()
    return [InstallJob.from_row(row) for row in rows]
