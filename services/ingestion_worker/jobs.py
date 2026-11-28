from __future__ import annotations

import time
import uuid

from services.api.database import connect


def claim_job(tenant_id: str, document_id: str, version: int, idempotency_key: str, lease_seconds: int = 300) -> str:
    """Lease-based claim mirroring feishu_connector.worker.claim_event.

    The connection must carry the tenant context: ingestion_jobs is protected
    by FORCE ROW LEVEL SECURITY, so an unscoped INSERT is rejected by
    PostgreSQL instead of silently writing to the wrong tenant.
    """
    db = connect(tenant_id)
    try:
        now = int(time.time())
        inserted = db.execute(
            "INSERT INTO ingestion_jobs(id,tenant_id,document_id,version,status,idempotency_key,lease_until) "
            "VALUES(?,?,?,?,'queued',?,?) ON CONFLICT (tenant_id, idempotency_key) DO NOTHING",
            (str(uuid.uuid4()), tenant_id, document_id, version, idempotency_key, now + lease_seconds),
        ).rowcount
        db.commit()
        row = db.execute(
            "SELECT status,lease_until FROM ingestion_jobs WHERE tenant_id=? AND idempotency_key=?",
            (tenant_id, idempotency_key),
        ).fetchone()
        if row["status"] == "indexed":
            return "done"
        if row["status"] == "processing" and int(row["lease_until"]) > now and inserted == 0:
            return "busy"
        db.execute(
            "UPDATE ingestion_jobs SET status='processing',attempts=attempts+1,last_error='',lease_until=?,updated_at=CURRENT_TIMESTAMP "
            "WHERE tenant_id=? AND idempotency_key=?",
            (now + lease_seconds, tenant_id, idempotency_key),
        )
        db.commit()
        return "claimed"
    finally:
        db.close()


def finish_job(tenant_id: str, idempotency_key: str) -> None:
    db = connect(tenant_id)
    try:
        db.execute(
            "UPDATE ingestion_jobs SET status='indexed',last_error='',lease_until=0,updated_at=CURRENT_TIMESTAMP "
            "WHERE tenant_id=? AND idempotency_key=?",
            (tenant_id, idempotency_key),
        )
        db.commit()
    finally:
        db.close()


def fail_job(tenant_id: str, idempotency_key: str, error: str) -> None:
    db = connect(tenant_id)
    try:
        db.execute(
            "UPDATE ingestion_jobs SET status='failed',last_error=?,lease_until=0,updated_at=CURRENT_TIMESTAMP "
            "WHERE tenant_id=? AND idempotency_key=?",
            (error[:1000], tenant_id, idempotency_key),
        )
        db.commit()
    finally:
        db.close()


def job_attempts(tenant_id: str, idempotency_key: str) -> int:
    db = connect(tenant_id)
    try:
        row = db.execute(
            "SELECT attempts FROM ingestion_jobs WHERE tenant_id=? AND idempotency_key=?",
            (tenant_id, idempotency_key),
        ).fetchone()
        return int(row["attempts"]) if row else 0
    finally:
        db.close()
