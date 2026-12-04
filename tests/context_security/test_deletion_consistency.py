"""Batch 3 · P1：删除一致性——PostgreSQL / Qdrant / 图谱同步清理。

文档删除必须同时带走：孤儿事实、来源候选、图谱边、向量点；多证据事实只掉
一条证据时必须存活。
"""
from __future__ import annotations

import uuid

import pytest
from testlib import issue_token, register_account

from services.api import database

pytestmark = pytest.mark.security


@pytest.fixture(autouse=True)
def _fresh_vector_store():
    from services.api import memory_retrieval

    memory_retrieval.reset_memory_store()
    yield
    memory_retrieval.reset_memory_store()


def _seed_document(db, tenant_id: str, user_id: str, filename: str) -> str:
    kb_id = str(uuid.uuid4())
    document_id = str(uuid.uuid4())
    db.execute(
        "INSERT INTO knowledge_bases(id,tenant_id,name,created_by) VALUES(?,?,?,?)",
        (kb_id, tenant_id, f"KB-{filename}", user_id),
    )
    db.execute(
        "INSERT INTO documents(id,tenant_id,knowledge_base_id,filename,media_type,content,byte_size,"
        "version,status,checksum,created_by) VALUES(?,?,?,?,'text/markdown','x',1,1,'indexed',?,?)",
        (document_id, tenant_id, kb_id, filename, uuid.uuid4().hex, user_id),
    )
    db.commit()
    return document_id


def _vector_point(tenant_id: str, document_id: str, text: str):
    from services.api.vector_store import VectorPoint, document_key

    key = document_key(document_id, 1)
    return VectorPoint(
        id=str(uuid.uuid4()),
        vector=[1.0, 0.0, 0.0],
        payload={
            "tenant_id": tenant_id,
            "knowledge_base_id": "kb",
            "document_id": document_id,
            "document_key": key,
            "chunk_index": 0,
            "text": text,
        },
    )


def test_document_deletion_is_consistent_across_pg_graph_and_vectors(monkeypatch):
    from services.api.context_facts import extract_and_store, list_facts
    from services.api.memory_governance import propose_fact_candidate
    from services.api.vector_store import get_vector_store

    monkeypatch.setattr("services.api.object_storage.delete_object", lambda key: None)

    account = register_account("DelConsist Tenant")
    tenant_id, user_id = account["user"]["tenant_id"], account["user"]["id"]
    db = database.connect(tenant_id)
    try:
        doc_a = _seed_document(db, tenant_id, user_id, "doc-a.md")
        doc_b = _seed_document(db, tenant_id, user_id, "doc-b.md")
        extract_and_store(db, tenant_id, doc_a, "赵六负责 Harbor 项目。")
        extract_and_store(db, tenant_id, doc_b, "赵六负责 Harbor 项目。")  # 同一事实双证据
        extract_and_store(db, tenant_id, doc_a, "钱七负责 Lake 项目。")  # 仅 doc_a 证据
        candidate_id = propose_fact_candidate(
            db, tenant_id, subject="孙八", predicate="OWNS", object_value="Island",
            valid_from=__import__("datetime").datetime(2025, 1, 1, tzinfo=__import__("datetime").UTC),
            source_document_id=doc_a, quote="x",
        )
        db.commit()

        store = get_vector_store()
        store.ensure(3)
        store.upsert(tenant_id, [_vector_point(tenant_id, doc_a, "a"), _vector_point(tenant_id, doc_b, "b")])
        relation_before = db.execute(
            "SELECT COUNT(*) AS n FROM entity_relations WHERE document_id=? AND tenant_id=?",
            (doc_a, tenant_id),
        ).fetchone()

        from fastapi.testclient import TestClient

        from services.api.main import app

        token = issue_token(user_id, tenant_id)
        with TestClient(app) as client:
            response = client.delete(
                f"/api/documents/{doc_a}", headers={"Authorization": f"Bearer {token}"},
            )
        assert response.status_code in (200, 204), response.text

        # 事实：仅 doc_a 证据的消失，双证据的存活。
        facts = list_facts(db, tenant_id, user_id, entity="赵六")
        assert len(facts) == 1
        assert list_facts(db, tenant_id, user_id, entity="钱七") == []

        # 候选：来源文档消失 → 归档为 rejected。
        row = db.execute(
            "SELECT status FROM fact_candidates WHERE id=? AND tenant_id=?",
            (candidate_id, tenant_id),
        ).fetchone()
        assert str(row["status"]) == "rejected"

        # 图谱：doc_a 的边消失。
        relation_after = db.execute(
            "SELECT COUNT(*) AS n FROM entity_relations WHERE document_id=? AND tenant_id=?",
            (doc_a, tenant_id),
        ).fetchone()
        assert int(relation_after["n"]) == 0

        # 向量：doc_a 的点消失，doc_b 的还在。
        remaining = store.all_point_ids(tenant_id)
        payloads = [point.payload for point in store.points.values()] if hasattr(store, "points") else []
        doc_ids = {p.get("document_id") for p in payloads if p.get("tenant_id") == tenant_id}
        assert doc_a not in doc_ids
        assert doc_b in doc_ids
        assert remaining  # doc_b 的点仍在
        assert int(relation_before["n"]) >= 0
    finally:
        db.close()


def test_propagate_document_deletion_counts_and_is_idempotent():
    from services.api.context_facts import extract_and_store, propagate_document_deletion
    from services.api.memory_governance import propose_fact_candidate

    account = register_account("DelConsist Count Tenant")
    tenant_id, user_id = account["user"]["tenant_id"], account["user"]["id"]
    db = database.connect(tenant_id)
    try:
        doc = _seed_document(db, tenant_id, user_id, "count.md")
        extract_and_store(db, tenant_id, doc, "周九负责 Mesa 项目。")
        propose_fact_candidate(
            db, tenant_id, subject="吴十", predicate="OWNS", object_value="Cliff",
            valid_from=__import__("datetime").datetime(2025, 1, 1, tzinfo=__import__("datetime").UTC),
            source_document_id=doc, quote="y",
        )
        db.commit()
        db.execute("DELETE FROM documents WHERE id=? AND tenant_id=?", (doc, tenant_id))

        first = propagate_document_deletion(db, tenant_id, doc)
        db.commit()
        assert first["archived_candidates"] == 1
        assert first["orphan_facts"] >= 1

        again = propagate_document_deletion(db, tenant_id, doc)
        db.commit()
        assert again == {"archived_candidates": 0, "orphan_facts": 0}
    finally:
        db.close()
