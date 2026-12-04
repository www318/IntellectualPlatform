"""KG-05 增量图谱构建器。

索引与图谱构建解耦：``ingestion_worker.pipeline`` 只负责文档索引，索引完成后
在**同一事务**里向 ``outbox_events`` 写入构建请求；relay 投递到
``ipx.knowledge_graph.jobs``，由 ``services.knowledge_graph.worker`` 消费。

构建任务记录在 ``kg_build_jobs``，幂等键固定为 ``<document_id>:<version>``，
因此 at-least-once 投递不会重复建图。实体投影本身可重放（先删本文档关联再
重建），事实投影会先清掉“只由本文档提供证据”的旧事实再重新写入。

图谱构建受既有开关控制：``IPX_GRAPH_ENABLED``（实体）与 ``IPX_CONTEXT_FACTS``
（事实/关系）。两者都关闭时任务仍会被记录为 COMPLETED（计数为 0），方便在
Graph Query API 中审计构建历史。
"""
from __future__ import annotations

import logging
import uuid
from datetime import datetime
from typing import Any

from services.api.database import connect

logger = logging.getLogger("ipx.knowledge_graph.builder")

BUILD_EVENT_TYPE = "ipx.knowledge_graph.build_requested.v1"
BUILD_QUEUE = "ipx.knowledge_graph.jobs"
DEFAULT_LEASE_SECONDS = 300


def build_idempotency_key(document_id: str, document_version: int | None) -> str:
    """一次文档版本构建对应一个任务；缺版本时使用 ``current`` 占位。"""
    return f"{document_id}:{document_version if document_version is not None else 'current'}"


def enqueue_build_request(
    db,
    tenant_id: str,
    document_id: str,
    document_version: int,
    *,
    knowledge_base_id: str | None = None,
    reason: str = "indexed",
) -> bool:
    """把构建请求写入 outbox（与索引状态同事务）。

    使用 savepoint：outbox 写入失败不能把文档索引事务一起拖垮。事件丢失时
    仍可通过 ``kg_build_jobs`` + 重建接口补建。
    """
    payload: dict[str, Any] = {
        "document_id": str(document_id),
        "version": int(document_version),
        "knowledge_base_id": knowledge_base_id or "",
        "reason": reason,
    }
    try:
        db.execute("SAVEPOINT kg_build_request")
        try:
            db.execute(
                "INSERT INTO outbox_events(id,tenant_id,aggregate_type,aggregate_id,event_type,payload) "
                "VALUES(?,?,?,?,?,?)",
                (
                    str(uuid.uuid4()), tenant_id, "document", str(document_id),
                    BUILD_EVENT_TYPE, payload,
                ),
            )
        except Exception:
            db.execute("ROLLBACK TO SAVEPOINT kg_build_request")
            raise
        db.execute("RELEASE SAVEPOINT kg_build_request")
        return True
    except Exception:
        logger.warning(
            "graph build request enqueue failed document=%s version=%s",
            document_id, document_version, exc_info=True,
        )
        return False


def claim_build_job(
    tenant_id: str,
    document_id: str,
    document_version: int | None,
    *,
    idempotency_key: str | None = None,
    ontology_version: int = 1,
    lease_seconds: int = DEFAULT_LEASE_SECONDS,
) -> str:
    """租约式领取构建任务，返回 ``claimed`` / ``busy`` / ``done``。"""
    key = idempotency_key or build_idempotency_key(document_id, document_version)
    db = connect(tenant_id)
    try:
        try:
            db.execute(
                "INSERT INTO kg_build_jobs"
                "(id,tenant_id,document_id,document_version,ontology_version,status,idempotency_key) "
                "VALUES(?,?,?,?,?,'PENDING',?) ON CONFLICT (tenant_id, idempotency_key) DO NOTHING",
                (
                    str(uuid.uuid4()), tenant_id, document_id, document_version,
                    int(ontology_version), key,
                ),
            )
        except Exception as error:
            # 文档已删除时复合外键会拒绝建任务；对 worker 来说是永久错误。
            from services.api.database import is_integrity_error

            if is_integrity_error(error):
                db.rollback()
                return "missing"
            raise
        row = db.execute(
            "SELECT status,started_at,"
            "started_at > now() - make_interval(secs => ?) AS leased "
            "FROM kg_build_jobs WHERE tenant_id=? AND idempotency_key=? FOR UPDATE",
            (int(lease_seconds), tenant_id, key),
        ).fetchone()
        if row is None:
            db.rollback()
            return "missing"
        if row["status"] == "COMPLETED":
            db.commit()
            return "done"
        if row["status"] == "RUNNING" and bool(row["leased"]):
            db.commit()
            return "busy"
        db.execute(
            "UPDATE kg_build_jobs SET status='RUNNING',started_at=now(),completed_at=NULL,"
            "last_error='' WHERE tenant_id=? AND idempotency_key=?",
            (tenant_id, key),
        )
        db.commit()
        return "claimed"
    finally:
        db.close()


def finish_build_job(
    tenant_id: str,
    idempotency_key: str,
    *,
    processed_count: int = 0,
    error_count: int = 0,
) -> None:
    db = connect(tenant_id)
    try:
        db.execute(
            "UPDATE kg_build_jobs SET status='COMPLETED',processed_count=?,error_count=?,"
            "last_error='',completed_at=now() WHERE tenant_id=? AND idempotency_key=?",
            (int(processed_count), int(error_count), tenant_id, idempotency_key),
        )
        db.commit()
    finally:
        db.close()


def fail_build_job(tenant_id: str, idempotency_key: str, error: str) -> None:
    db = connect(tenant_id)
    try:
        db.execute(
            "UPDATE kg_build_jobs SET status='FAILED',last_error=?,completed_at=now() "
            "WHERE tenant_id=? AND idempotency_key=?",
            (str(error)[:1000], tenant_id, idempotency_key),
        )
        db.commit()
    finally:
        db.close()


def build_document_graph(
    db,
    tenant_id: str,
    document_id: str,
    document_version: int | None = None,
) -> dict[str, Any]:
    """重建一篇文档的图谱投影，返回写入计数。

    投影全部可重放：实体关联先删后建；事实按确定性 id 复用，来源证据 upsert。
    文档不存在或版本不匹配属于永久错误，由 worker 直接送死信队列。
    """
    row = db.execute(
        "SELECT id,version,content,created_at FROM documents WHERE tenant_id=? AND id=?",
        (tenant_id, document_id),
    ).fetchone()
    if row is None:
        raise LookupError(f"document {document_id} was not found for tenant")
    current_version = int(row["version"])
    if document_version is not None and int(document_version) != current_version:
        raise ValueError(
            f"document {document_id} version {current_version} does not match build request {document_version}"
        )
    content = row["content"] or ""

    entities = 0
    from services.api import graph_index

    if graph_index.enabled():
        entities = graph_index.index_document_entities(db, tenant_id, document_id, content)

    facts = 0
    from services.api.context_facts import extract_and_store, extraction_enabled

    if extraction_enabled():
        created_at = row["created_at"]
        default_from = created_at if isinstance(created_at, datetime) else None
        facts = extract_and_store(
            db, tenant_id, document_id, content, default_from=default_from,
        )

    relations = int(
        db.execute(
            "SELECT COUNT(DISTINCT relation_id) FROM entity_relation_evidence "
            "WHERE tenant_id=? AND document_id=? AND status='ACTIVE'",
            (tenant_id, document_id),
        ).fetchone()[0]
    )
    result = {
        "document_id": str(document_id),
        "version": current_version,
        "entities": int(entities),
        "facts": int(facts),
        "relations": relations,
    }
    logger.info(
        "graph projection built document=%s version=%s entities=%d facts=%d relations=%d",
        document_id, current_version, entities, facts, relations,
    )
    return result
