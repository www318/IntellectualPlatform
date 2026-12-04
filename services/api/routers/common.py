"""Helpers shared by more than one router."""
from __future__ import annotations

from datetime import UTC, datetime

from fastapi import HTTPException

from services.api.audit_log import record_event
from services.api.ingestion_events import build_uploaded_event, ingestion_mode, publish_uploaded
from services.harness_plugins.rag_knowledge import answer as knowledge_answer
from services.harness_plugins.rag_knowledge import answer_streaming as knowledge_answer_streaming
from services.ingestion_worker.pipeline import index_document


def audit(db, auth, action: str, resource_type: str, resource_id: str, details: dict | None = None):
    record_event(
        db,
        tenant_id=auth["tenant"],
        user_id=auth["sub"],
        action=action,
        resource_type=resource_type,
        resource_id=resource_id,
        details=details,
    )


def db_datetime(value):
    if isinstance(value, datetime):
        return value.replace(tzinfo=UTC) if value.tzinfo is None else value
    parsed = datetime.fromisoformat(value)
    return parsed.replace(tzinfo=UTC) if parsed.tzinfo is None else parsed


def is_admin(db, auth) -> bool:
    """Whether the caller holds the tenant administrator role."""
    return db.execute(
        "SELECT 1 FROM user_roles ur JOIN roles r ON r.id=ur.role_id "
        "WHERE ur.user_id=? AND r.tenant_id=? AND r.name='admin'",
        (auth["sub"], auth["tenant"]),
    ).fetchone() is not None


def require_admin(db, auth):
    if not is_admin(db, auth):
        # 安全审计：记录「非管理员访问管理面」的拒绝（尽力而为，不阻断 403）。
        from services.api.audit_log import record_security_event

        record_security_event(
            db,
            tenant_id=auth.get("tenant"),
            event="admin_access_denied",
            outcome="denied",
            actor=auth.get("sub"),
        )
        raise HTTPException(403, "Tenant administrator role required")


def user_row(db, user_id: str):
    row = db.execute(
        "SELECT id, tenant_id, email, display_name, bio, avatar_key, avatar_media_type, profile_updated_at "
        "FROM users WHERE id = ? AND status='active'", (user_id,)
    ).fetchone()
    if not row:
        raise HTTPException(401, "User no longer exists")
    return dict(row)


def owned_kb(db, tenant_id: str, kb_id: str):
    row = db.execute(
        "SELECT id, name, description, created_at FROM knowledge_bases WHERE id=? AND tenant_id=?",
        (kb_id, tenant_id),
    ).fetchone()
    if not row:
        raise HTTPException(404, "Knowledge base not found")
    return dict(row)


def dispatch_ingestion(db, tenant_id: str, row) -> str:
    """Index inline (sync mode) or enqueue document.uploaded (async mode)."""
    if ingestion_mode() == "async":
        db.execute("UPDATE documents SET status='queued',index_error='' WHERE id=? AND tenant_id=?", (row["id"], tenant_id))
        db.commit()
        try:
            publish_uploaded(build_uploaded_event(
                tenant_id, str(row["id"]), str(row["knowledge_base_id"]),
                str(row["object_key"]), str(row["checksum"]), int(row["version"]),
            ))
        except Exception as error:
            db.execute(
                "UPDATE documents SET status='failed',index_error=? WHERE id=? AND tenant_id=?",
                (f"ingestion queue unavailable: {error}"[:1000], row["id"], tenant_id),
            )
            db.commit()
            raise HTTPException(503, "Ingestion queue is unavailable") from error
        return "queued"
    try:
        index_document(db, tenant_id, str(row["id"]), int(row["version"]))
    except Exception as error:
        raise HTTPException(503, f"Document indexing failed: {error}") from error
    return "indexed"
