"""KG-05 增量图谱构建器：outbox 触发、任务幂等与投影重放。"""
from __future__ import annotations

import json
import uuid

import pytest

from services.api import database
from services.knowledge_graph import builder, worker
from services.outbox_relay import relay

CONTENT = "张三负责 IPX 项目，自 2025 年 1 月起。"


@pytest.fixture()
def tenant():
    from conftest import register_account

    account = register_account("KG Build Tenant")
    tenant_id = account["user"]["tenant_id"]
    user_id = account["user"]["id"]
    db = database.connect(tenant_id)
    kb_id = str(uuid.uuid4())
    db.execute(
        "INSERT INTO knowledge_bases(id,tenant_id,name,created_by) VALUES(?,?,'KB',?)",
        (kb_id, tenant_id, user_id),
    )
    db.commit()
    yield account, db, kb_id
    db.close()


def _document(db, tenant_id: str, kb_id: str, user_id: str, content: str, *, status: str = "indexed") -> str:
    document_id = str(uuid.uuid4())
    db.execute(
        "INSERT INTO documents(id,tenant_id,knowledge_base_id,filename,media_type,content,byte_size,"
        "version,status,checksum,created_by) "
        "VALUES(?,?,?,'a.md','text/markdown',?,?,1,?,?,?)",
        (document_id, tenant_id, kb_id, content, len(content.encode()), status, uuid.uuid4().hex, user_id),
    )
    db.commit()
    return document_id


def _payload(row) -> dict:
    value = row["payload"]
    return json.loads(value) if isinstance(value, str) else value


def test_enqueue_writes_routed_outbox_event(tenant):
    account, db, kb_id = tenant
    tenant_id, user_id = account["user"]["tenant_id"], account["user"]["id"]
    document_id = _document(db, tenant_id, kb_id, user_id, CONTENT)

    assert builder.enqueue_build_request(db, tenant_id, document_id, 1, knowledge_base_id=kb_id)
    db.commit()

    row = db.execute(
        "SELECT event_type,aggregate_type,aggregate_id,payload FROM outbox_events"
    ).fetchone()
    assert row["event_type"] == builder.BUILD_EVENT_TYPE
    assert row["aggregate_type"] == "document"
    assert str(row["aggregate_id"]) == document_id
    payload = _payload(row)
    assert payload["document_id"] == document_id and payload["version"] == 1
    assert relay.resolve_queue(builder.BUILD_EVENT_TYPE) == builder.BUILD_QUEUE


def test_build_job_claim_is_idempotent(tenant):
    account, db, kb_id = tenant
    tenant_id, user_id = account["user"]["tenant_id"], account["user"]["id"]
    document_id = _document(db, tenant_id, kb_id, user_id, CONTENT)
    key = builder.build_idempotency_key(document_id, 1)

    assert builder.claim_build_job(tenant_id, document_id, 1) == "claimed"
    assert builder.claim_build_job(tenant_id, document_id, 1) == "busy"

    builder.finish_build_job(tenant_id, key, processed_count=2)
    assert builder.claim_build_job(tenant_id, document_id, 1) == "done"
    row = db.execute(
        "SELECT status,processed_count FROM kg_build_jobs WHERE tenant_id=? AND idempotency_key=?",
        (tenant_id, key),
    ).fetchone()
    assert row["status"] == "COMPLETED" and row["processed_count"] == 2


def test_build_projects_entities_facts_and_relation_evidence(tenant, monkeypatch):
    account, db, kb_id = tenant
    tenant_id, user_id = account["user"]["tenant_id"], account["user"]["id"]
    document_id = _document(db, tenant_id, kb_id, user_id, CONTENT)
    monkeypatch.setenv("IPX_GRAPH_ENABLED", "true")
    monkeypatch.setenv("IPX_CONTEXT_FACTS", "true")

    result = builder.build_document_graph(db, tenant_id, document_id, 1)

    assert result["facts"] == 1
    assert result["entities"] >= 1
    assert result["relations"] == 1
    relation = db.execute("SELECT relation,status FROM entity_relations").fetchone()
    assert relation["relation"] == "RESPONSIBLE_FOR" and relation["status"] == "ACTIVE"
    evidence = db.execute("SELECT document_id FROM entity_relation_evidence").fetchone()
    assert str(evidence["document_id"]) == document_id

    # 重放不产生重复关系证据。
    builder.build_document_graph(db, tenant_id, document_id, 1)
    duplicates = db.execute(
        "SELECT COUNT(*) FROM entity_relation_evidence WHERE document_id=?", (document_id,)
    ).fetchone()[0]
    assert duplicates == 1


def test_worker_builds_once_and_marks_job_completed(tenant, monkeypatch):
    account, db, kb_id = tenant
    tenant_id, user_id = account["user"]["tenant_id"], account["user"]["id"]
    document_id = _document(db, tenant_id, kb_id, user_id, CONTENT)
    monkeypatch.setenv("IPX_GRAPH_ENABLED", "true")
    monkeypatch.setenv("IPX_CONTEXT_FACTS", "true")
    event = {
        "type": builder.BUILD_EVENT_TYPE,
        "tenant_id": tenant_id,
        "data": {"document_id": document_id, "version": 1},
    }

    assert worker.handle_event(event) == "built"
    assert worker.handle_event(event) == "done"
    job = db.execute(
        "SELECT status,processed_count FROM kg_build_jobs WHERE tenant_id=?",
        (tenant_id,),
    ).fetchone()
    assert job["status"] == "COMPLETED" and job["processed_count"] >= 2


def test_missing_document_is_a_permanent_failure(tenant):
    account, _db, _kb = tenant
    event = {
        "type": builder.BUILD_EVENT_TYPE,
        "tenant_id": account["user"]["tenant_id"],
        "data": {"document_id": str(uuid.uuid4()), "version": 1},
    }
    with pytest.raises(worker.PermanentBuildError):
        worker.handle_event(event)


def test_pipeline_enqueues_build_request_after_indexing(tenant, monkeypatch):
    from services.api.embeddings import HashEmbedder
    from services.api.vector_store import MemoryVectorStore
    from services.ingestion_worker.pipeline import index_document

    account, db, kb_id = tenant
    tenant_id, user_id = account["user"]["tenant_id"], account["user"]["id"]
    document_id = _document(db, tenant_id, kb_id, user_id, CONTENT * 20, status="queued")

    index_document(
        db, tenant_id, document_id, 1,
        embedder=HashEmbedder(16), store=MemoryVectorStore(),
    )

    rows = db.execute("SELECT event_type,payload FROM outbox_events").fetchall()
    events = [(_payload(row), row["event_type"]) for row in rows]
    assert any(
        event_type == builder.BUILD_EVENT_TYPE and payload["document_id"] == document_id
        for payload, event_type in events
    )
