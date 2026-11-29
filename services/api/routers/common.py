"""Helpers shared by more than one router."""
from __future__ import annotations

import json
import uuid
from datetime import UTC, datetime

from fastapi import HTTPException

from services.api.hybrid_retrieval import retrieve as hybrid_retrieve
from services.api.ingestion_events import build_uploaded_event, ingestion_mode, publish_uploaded
from services.ingestion_worker.pipeline import index_document
from services.model_gateway.answer import generate_answer
from services.observability import record_exception, span


def audit(db, auth, action: str, resource_type: str, resource_id: str, details: dict | None = None):
    db.execute(
        "INSERT INTO audit_logs(id,tenant_id,user_id,action,resource_type,resource_id,details) VALUES(?,?,?,?,?,?,?)",
        (str(uuid.uuid4()), auth["tenant"], auth["sub"], action, resource_type, resource_id, json.dumps(details or {}, ensure_ascii=False)),
    )


def db_datetime(value):
    if isinstance(value, datetime):
        return value.replace(tzinfo=UTC) if value.tzinfo is None else value
    parsed = datetime.fromisoformat(value)
    return parsed.replace(tzinfo=UTC) if parsed.tzinfo is None else parsed


def require_admin(db, auth):
    row = db.execute(
        "SELECT 1 FROM user_roles ur JOIN roles r ON r.id=ur.role_id "
        "WHERE ur.user_id=? AND r.tenant_id=? AND r.name='admin'",
        (auth["sub"], auth["tenant"]),
    ).fetchone()
    if not row:
        raise HTTPException(403, "Tenant administrator role required")


def user_row(db, user_id: str):
    row = db.execute(
        "SELECT id, tenant_id, email, display_name FROM users WHERE id = ?", (user_id,)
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


def knowledge_answer(db, tenant_id: str, kb_id: str, question: str, limit: int, user_id: str | None = None) -> dict:
    """Retrieve then answer, traced as one operation with its retrieval shape."""
    from services.api.document_acl import filter_visible_hits

    with span("ipx.knowledge.answer", {
        "ipx.tenant_id": tenant_id, "ipx.knowledge_base_id": kb_id, "ipx.limit": limit,
    }) as current:
        try:
            hits = hybrid_retrieve(db, tenant_id, kb_id, question, limit)
            hits = filter_visible_hits(db, tenant_id, user_id, hits)
            if current is not None:
                current.set_attribute("ipx.hit_count", len(hits))
                current.set_attribute("ipx.top_score", float(hits[0].get("score", 0)) if hits else 0.0)
            facts: list[str] = []
            if user_id:
                from services.api import context_facts

                if context_facts.retrieval_enabled():
                    facts = context_facts.facts_for_question(db, tenant_id, user_id, question)
            result = generate_answer(db, tenant_id, question, hits, facts=facts)
            if current is not None:
                current.set_attribute("ipx.answer_mode", result.get("mode", ""))
            return result
        except Exception as error:
            record_exception(current, error)
            raise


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
