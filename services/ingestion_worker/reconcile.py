"""Vector/relational drift reconciliation.

PostgreSQL is the source of truth for chunks; Qdrant holds their vectors. The
two can drift: a document deleted while Qdrant was unreachable, an extraction
crash between the chunk insert and the vector upsert, a manual ``DELETE``.

What is compared
----------------
Point IDs are deterministic (``uuid5(document:version:chunk_index)``), so the
check does not need payloads: build the expected ID set from the **current
version of every indexed document** — exactly what retrieval serves — and
compare it with the IDs actually present in the collection.

* **orphan** — a vector with no chunk row. Safe to delete; nothing can retrieve
  it because the chunk row that would hydrate it is gone.
* **missing** — a chunk row with no vector. Retrieval silently loses it, so the
  document is marked ``pending`` and the ingestion queue reindexes it.

The job is idempotent and safe to run on a schedule in several replicas: it
only deletes points it proved unreachable, and re-marking a document pending is
a no-op once reindexed.
"""
from __future__ import annotations

import json
import logging
import os
import time
import uuid
from dataclasses import dataclass, field
from typing import Any

from services.api.vector_store import VectorStore, get_vector_store, point_id

logger = logging.getLogger("ipx.reconcile")


@dataclass
class DriftReport:
    expected: int = 0
    actual: int = 0
    orphan_ids: list[str] = field(default_factory=list)
    missing: list[dict[str, Any]] = field(default_factory=list)
    deleted: int = 0
    requeued_documents: list[str] = field(default_factory=list)
    checked_at: str = ""

    @property
    def consistent(self) -> bool:
        return not self.orphan_ids and not self.missing

    def as_dict(self) -> dict[str, Any]:
        return {
            "expected": self.expected,
            "actual": self.actual,
            "orphans": len(self.orphan_ids),
            "missing": len(self.missing),
            "deleted": self.deleted,
            "requeued_documents": self.requeued_documents,
            "consistent": self.consistent,
            "checked_at": self.checked_at,
        }


def expected_points(conn, *, postgres: bool = False, max_details: int = 200) -> tuple[dict[str, dict[str, Any]], list[str]]:
    """Map point id -> its chunk identity, for every served document version.

    RLS is forced on ``document_chunks``, so the scan walks tenants and sets
    ``app.tenant_id`` per tenant instead of weakening the policy.
    """
    from services.api.database import set_tenant_context

    tenants = [str(row[0]) for row in conn.execute("SELECT id FROM tenants").fetchall()]
    expected: dict[str, dict[str, Any]] = {}
    for tenant_id in tenants:
        if postgres:
            set_tenant_context(conn, tenant_id)
        # Only the document's current version is served, so only it is expected.
        # Status is deliberately ignored: a document that is mid-reindex or
        # failed still owns its chunks, and deleting its vectors because of a
        # transient status would throw away the expensive part of ingestion.
        rows = conn.execute(
            "SELECT c.document_id,c.version,c.chunk_index FROM document_chunks c "
            "JOIN documents d ON d.id=c.document_id AND d.tenant_id=c.tenant_id AND d.version=c.version "
            "WHERE c.tenant_id=?",
            (tenant_id,),
        ).fetchall()
        for row in rows:
            document_id = str(row["document_id"])
            version = int(row["version"])
            chunk_index = int(row["chunk_index"])
            expected[point_id(document_id, version, chunk_index)] = {
                "tenant_id": tenant_id,
                "document_id": document_id,
                "version": version,
                "chunk_index": chunk_index,
            }
    return expected, tenants


def check_drift(conn, store: VectorStore, *, postgres: bool = False) -> DriftReport:
    expected, _ = expected_points(conn, postgres=postgres)
    actual = store.all_point_ids()
    report = DriftReport(
        expected=len(expected),
        actual=len(actual),
        orphan_ids=sorted(actual - set(expected)),
        missing=[expected[key] for key in sorted(set(expected) - actual)][:200],
        checked_at=time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
    )
    return report


def repair(conn, store: VectorStore, report: DriftReport, *, postgres: bool = False, requeue: bool = True,
           publisher=None) -> DriftReport:
    """Delete orphan vectors and re-queue documents that lost their vectors."""
    if report.orphan_ids:
        report.deleted = store.delete_points(report.orphan_ids)
        logger.warning("deleted %d orphan vectors", report.deleted)
    if not requeue or not report.missing:
        return report

    from services.api.database import set_tenant_context

    # Group by tenant: RLS is forced on documents/ingestion_jobs, so each write
    # has to run with the owning tenant in scope.
    by_tenant: dict[str, list[dict[str, Any]]] = {}
    for item in report.missing:
        by_tenant.setdefault(str(item["tenant_id"]), []).append(item)

    from services.api.ingestion_events import build_uploaded_event, publish_uploaded

    publish = publisher or publish_uploaded
    for tenant_id, items in by_tenant.items():
        if postgres:
            set_tenant_context(conn, tenant_id)
        for document_id in sorted({str(item["document_id"]) for item in items}):
            row = conn.execute(
                "SELECT version,knowledge_base_id,object_key,checksum FROM documents WHERE id=? AND tenant_id=?",
                (document_id, tenant_id),
            ).fetchone()
            if not row:
                continue
            version = int(row["version"])
            # Publish first: if the broker is down nothing is marked, so the
            # next reconciliation pass sees the same drift and retries.
            try:
                publish(build_uploaded_event(
                    tenant_id, document_id, str(row["knowledge_base_id"]),
                    str(row["object_key"]), str(row["checksum"]), version,
                ))
            except Exception as error:
                logger.warning("could not re-queue document %s for reindex: %s", document_id, error)
                continue
            updated = conn.execute(
                "UPDATE documents SET status='pending',index_error='vector drift detected; reindex queued' "
                "WHERE id=? AND tenant_id=?",
                (document_id, tenant_id),
            ).rowcount
            if not updated:
                continue
            report.requeued_documents.append(document_id)
            conn.execute(
                "INSERT INTO ingestion_jobs(id,tenant_id,document_id,version,status,idempotency_key) "
                "VALUES(?,?,?,?,'queued',?) ON CONFLICT(tenant_id,idempotency_key) DO UPDATE SET status='queued'",
                (str(uuid.uuid4()), tenant_id, document_id, version, f"{document_id}:{version}"),
            )
    conn.commit()
    logger.warning("requeued %d documents for reindex", len(report.requeued_documents))
    return report


def run_once(conn, store: VectorStore | None = None, *, postgres: bool = False, repair_drift: bool = True,
             publisher=None) -> dict[str, Any]:
    store = store or get_vector_store()
    report = check_drift(conn, store, postgres=postgres)
    if not report.consistent and repair_drift:
        report = repair(conn, store, report, postgres=postgres, publisher=publisher)
    summary = report.as_dict()
    level = logging.INFO if report.consistent or repair_drift else logging.WARNING
    logger.log(level, "vector reconciliation %s", json.dumps(summary, ensure_ascii=False))
    return summary


def main() -> None:
    from services.api.database import connect, initialize, is_postgres

    logging.basicConfig(level=os.getenv("LOG_LEVEL", "INFO"))
    initialize()
    interval = float(os.getenv("IPX_RECONCILE_INTERVAL_SECONDS", "3600"))
    repair_enabled = os.getenv("IPX_RECONCILE_REPAIR", "true").strip().lower() in {"1", "true", "yes", "on"}
    run_once_flag = os.getenv("IPX_RECONCILE_ONCE", "").strip().lower() in {"1", "true", "yes", "on"}
    logger.info("reconcile started interval=%.0fs repair=%s", interval, repair_enabled)
    while True:
        conn = connect()
        try:
            run_once(conn, postgres=is_postgres(), repair_drift=repair_enabled)
        except Exception:
            logger.exception("vector reconciliation failed")
        finally:
            conn.close()
        if run_once_flag:
            return
        time.sleep(interval)


if __name__ == "__main__":
    main()
