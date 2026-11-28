from __future__ import annotations

import uuid

TENANT = str(uuid.uuid4())
USER = str(uuid.uuid4())
KB = str(uuid.uuid4())
DOC = str(uuid.uuid4())


def _seed(tmp_path, monkeypatch, content: str):
    from services.api import database

    database.initialize()
    db = database.connect()
    db.execute("INSERT INTO tenants(id,name,slug) VALUES(?, 'T', ?)", (TENANT, TENANT))
    db.execute("INSERT INTO users(id,tenant_id,email,display_name,password_hash) VALUES(?,?,'u@e','U','h')", (USER, TENANT))
    db.execute("INSERT INTO knowledge_bases(id,tenant_id,name,created_by) VALUES(?,?,'KB',?)", (KB, TENANT, USER))
    db.execute(
        "INSERT INTO documents(id,tenant_id,knowledge_base_id,filename,media_type,content,byte_size,version,status,checksum,object_key,created_by) "
        "VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
        (DOC, TENANT, KB, "handbook.md", "text/markdown", content, len(content), 1, "queued", uuid.uuid4().hex, "k", USER),
    )
    db.commit()
    return db


def test_index_document_persists_chunks_and_is_idempotent(tmp_path, monkeypatch):
    from services.api.embeddings import HashEmbedder
    from services.api.vector_store import MemoryVectorStore
    from services.ingestion_worker.pipeline import index_document

    db = _seed(tmp_path, monkeypatch, "员工年假二十天。" * 100)
    store, embedder = MemoryVectorStore(), HashEmbedder(32)
    assert index_document(db, TENANT, DOC, 1, embedder=embedder, store=store) > 0
    first = db.execute("SELECT count(*) FROM document_chunks").fetchone()[0]
    index_document(db, TENANT, DOC, 1, embedder=embedder, store=store)
    assert db.execute("SELECT count(*) FROM document_chunks").fetchone()[0] == first
    row = db.execute("SELECT status,chunk_count FROM documents WHERE id=?", (DOC,)).fetchone()
    assert row["status"] == "indexed" and row["chunk_count"] == first


def test_empty_document_marks_failed(tmp_path, monkeypatch):
    import pytest
    from services.api.embeddings import HashEmbedder
    from services.api.vector_store import MemoryVectorStore
    from services.ingestion_worker.pipeline import index_document

    db = _seed(tmp_path, monkeypatch, "")
    db.execute("UPDATE documents SET object_key='' WHERE id=?", (DOC,))
    db.commit()
    with pytest.raises(ValueError):
        index_document(db, TENANT, DOC, 1, embedder=HashEmbedder(32), store=MemoryVectorStore())
    row = db.execute("SELECT status,index_error FROM documents WHERE id=?", (DOC,)).fetchone()
    assert row["status"] == "failed" and row["index_error"]


def test_version_mismatch_is_rejected(tmp_path, monkeypatch):
    import pytest
    from services.api.embeddings import HashEmbedder
    from services.api.vector_store import MemoryVectorStore
    from services.ingestion_worker.pipeline import index_document

    db = _seed(tmp_path, monkeypatch, "内容")
    with pytest.raises(ValueError):
        index_document(db, TENANT, DOC, 2, embedder=HashEmbedder(32), store=MemoryVectorStore())


def test_document_ir_pipeline_stores_ir_and_parent_child_chunks(tmp_path, monkeypatch):
    from services.api.embeddings import HashEmbedder
    from services.api.vector_store import MemoryVectorStore
    from services.ingestion_worker.pipeline import index_document

    content = "# 总则\n\n员工年假十五天。\n\n## 申请\n\n提前三个工作日申请，主管审批。"
    db = _seed(tmp_path, monkeypatch, content)
    monkeypatch.setenv("IPX_DOCUMENT_IR", "native")
    count = index_document(db, TENANT, DOC, 1, embedder=HashEmbedder(32), store=MemoryVectorStore())

    assert count >= 2
    kinds = [row["chunk_kind"] for row in db.execute("SELECT chunk_kind FROM document_chunks").fetchall()]
    assert "parent" in kinds and "text" in kinds
    children = db.execute(
        "SELECT parent_chunk_index FROM document_chunks WHERE chunk_kind <> 'parent'"
    ).fetchall()
    assert children and all(row["parent_chunk_index"] is not None for row in children)
    ir = db.execute("SELECT ir_json FROM documents WHERE id=?", (DOC,)).fetchone()["ir_json"]
    assert ir and "pages" in ir
    assert db.execute("SELECT chunk_count FROM documents WHERE id=?", (DOC,)).fetchone()["chunk_count"] == count


def test_pdf_page_intervals_are_saved_with_chunks(tmp_path, monkeypatch):
    from services.api.embeddings import HashEmbedder
    from services.api.vector_store import MemoryVectorStore
    from services.ingestion_worker import pipeline

    pages = ["第一页内容" * 120, "第二页内容" * 120]
    db = _seed(tmp_path, monkeypatch, "\n\n".join(pages))
    db.execute("UPDATE documents SET filename='manual.pdf',media_type='application/pdf' WHERE id=?", (DOC,))
    db.commit()
    monkeypatch.setattr(pipeline.object_storage, "read_object", lambda key: b"pdf")
    monkeypatch.setattr(pipeline, "extract_pdf_pages", lambda payload: pages)
    pipeline.index_document(db, TENANT, DOC, 1, embedder=HashEmbedder(32), store=MemoryVectorStore())
    rows = db.execute("SELECT page_start,page_end FROM document_chunks ORDER BY chunk_index").fetchall()
    assert rows and rows[0]["page_start"] == 1
    assert rows[-1]["page_end"] == 2
    assert all(row["page_start"] == row["page_end"] for row in rows)
