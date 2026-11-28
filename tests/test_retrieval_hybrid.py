from __future__ import annotations


def test_exact_vehicle_identifier_precedes_related_family():
    from services.api.hybrid_retrieval import prioritize_query_entities

    hits = [
        {"text": "瑞虎 7PLUS 的置换与个贷政策不同享", "score": 0.9, "chunk_index": 1},
        {"text": "瑞虎 7L 的置换与个贷政策不能同时享受", "score": 0.2, "chunk_index": 2},
    ]
    assert prioritize_query_entities("瑞虎7L的置换与个贷政策能否同享？", hits)[0]["chunk_index"] == 2

import uuid

TENANT_1 = str(uuid.uuid4())
TENANT_2 = str(uuid.uuid4())
USER_1 = str(uuid.uuid4())
USER_2 = str(uuid.uuid4())
KB_1 = str(uuid.uuid4())
KB_2 = str(uuid.uuid4())
DOC_1, DOC_2, DOC_3 = str(uuid.uuid4()), str(uuid.uuid4()), str(uuid.uuid4())


def _seed(tmp_path, monkeypatch):
    from services.api import database
    from services.api.embeddings import HashEmbedder
    from services.api.vector_store import MemoryVectorStore
    from services.ingestion_worker.pipeline import index_document

    database.initialize()
    db = database.connect()
    db.execute("INSERT INTO tenants(id,name,slug) VALUES(?, 'T1', ?)", (TENANT_1, TENANT_1))
    db.execute("INSERT INTO tenants(id,name,slug) VALUES(?, 'T2', ?)", (TENANT_2, TENANT_2))
    db.execute("INSERT INTO users(id,tenant_id,email,display_name,password_hash) VALUES(?,?,'u1@e','U1','h')", (USER_1, TENANT_1))
    db.execute("INSERT INTO users(id,tenant_id,email,display_name,password_hash) VALUES(?,?,'u2@e','U2','h')", (USER_2, TENANT_2))
    db.execute("INSERT INTO knowledge_bases(id,tenant_id,name,created_by) VALUES(?,?,'KB1',?)", (KB_1, TENANT_1, USER_1))
    db.execute("INSERT INTO knowledge_bases(id,tenant_id,name,created_by) VALUES(?,?,'KB2',?)", (KB_2, TENANT_2, USER_2))
    for doc_id, tenant, kb, version, content in (
        (DOC_1, TENANT_1, KB_1, 1, "旧版政策：员工年假十天。"),
        (DOC_2, TENANT_1, KB_1, 2, "新版政策：员工年假二十天，需提前申请。"),
        (DOC_3, TENANT_2, KB_2, 1, "另一个租户：年假三十天。"),
    ):
        db.execute(
            "INSERT INTO documents(id,tenant_id,knowledge_base_id,filename,media_type,content,byte_size,version,status,checksum,object_key,created_by) "
            "VALUES(?,?,?,?,?,?,?,?,'queued',?,?,?)",
            (doc_id, tenant, kb, "handbook.md", "text/markdown", content, len(content), version, uuid.uuid4().hex, f"key-{doc_id}", USER_1 if tenant == TENANT_1 else USER_2),
        )
    db.commit()
    store = MemoryVectorStore()
    embedder = HashEmbedder(64)
    for doc_id, version in ((DOC_1, 1), (DOC_2, 2), (DOC_3, 1)):
        tenant = TENANT_1 if doc_id in {DOC_1, DOC_2} else TENANT_2
        index_document(db, tenant, doc_id, version, embedder=embedder, store=store)
    return db, embedder, store


def test_hybrid_retrieval_returns_only_active_version(tmp_path, monkeypatch):
    from services.api.hybrid_retrieval import retrieve

    db, embedder, store = _seed(tmp_path, monkeypatch)
    hits = retrieve(db, TENANT_1, KB_1, "年假有几天", 5, embedder=embedder, store=store)
    assert hits
    assert {hit["version"] for hit in hits} == {2}
    assert hits[0]["filename"] == "handbook.md"
    assert "start_offset" in hits[0] and "end_offset" in hits[0]


def test_hybrid_retrieval_is_tenant_isolated(tmp_path, monkeypatch):
    from services.api.hybrid_retrieval import retrieve

    db, embedder, store = _seed(tmp_path, monkeypatch)
    hits = retrieve(db, TENANT_1, KB_1, "年假三十天", 5, embedder=embedder, store=store)
    assert all("另一个租户" not in hit["text"] for hit in hits)


def test_bm25_mode_uses_legacy_search(tmp_path, monkeypatch):
    from services.api.hybrid_retrieval import retrieve

    db, embedder, store = _seed(tmp_path, monkeypatch)
    monkeypatch.setenv("IPX_RETRIEVAL_MODE", "bm25")
    hits = retrieve(db, TENANT_1, KB_1, "年假二十天", 5, embedder=embedder, store=store)
    assert hits and all(hit["version"] == 2 for hit in hits)
