from __future__ import annotations

import uuid


def _seed(tmp_path, monkeypatch, content: str):
    from services.api import database

    monkeypatch.setattr(database, "DB_PATH", str(tmp_path / "ingestion.db"))
    database.initialize()
    db = database.connect()
    db.execute("INSERT INTO tenants(id,name,slug) VALUES('t1','T','t')")
    db.execute("INSERT INTO users(id,tenant_id,email,display_name,password_hash) VALUES('u1','t1','u@e','U','h')")
    db.execute("INSERT INTO knowledge_bases(id,tenant_id,name) VALUES('kb1','t1','KB')")
    db.execute(
        "INSERT INTO documents(id,tenant_id,knowledge_base_id,filename,media_type,content,byte_size,version,status,checksum,object_key,created_by) "
        "VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
        ("d1", "t1", "kb1", "handbook.md", "text/markdown", content, len(content), 1, "queued", uuid.uuid4().hex, "k", "u1"),
    )
    db.commit()
    return db


def test_index_document_persists_chunks_and_is_idempotent(tmp_path, monkeypatch):
    from services.api.embeddings import HashEmbedder
    from services.api.vector_store import MemoryVectorStore
    from services.ingestion_worker.pipeline import index_document

    db = _seed(tmp_path, monkeypatch, "员工年假二十天。" * 100)
    store, embedder = MemoryVectorStore(), HashEmbedder(32)
    assert index_document(db, "t1", "d1", 1, embedder=embedder, store=store) > 0
    first = db.execute("SELECT count(*) FROM document_chunks").fetchone()[0]
    index_document(db, "t1", "d1", 1, embedder=embedder, store=store)
    assert db.execute("SELECT count(*) FROM document_chunks").fetchone()[0] == first
    row = db.execute("SELECT status,chunk_count FROM documents WHERE id='d1'").fetchone()
    assert row["status"] == "indexed" and row["chunk_count"] == first


def test_empty_document_marks_failed(tmp_path, monkeypatch):
    import pytest
    from services.api.embeddings import HashEmbedder
    from services.api.vector_store import MemoryVectorStore
    from services.ingestion_worker.pipeline import index_document

    db = _seed(tmp_path, monkeypatch, "")
    db.execute("UPDATE documents SET object_key='' WHERE id='d1'")
    db.commit()
    with pytest.raises(ValueError):
        index_document(db, "t1", "d1", 1, embedder=HashEmbedder(32), store=MemoryVectorStore())
    row = db.execute("SELECT status,index_error FROM documents WHERE id='d1'").fetchone()
    assert row["status"] == "failed" and row["index_error"]


def test_version_mismatch_is_rejected(tmp_path, monkeypatch):
    import pytest
    from services.api.embeddings import HashEmbedder
    from services.api.vector_store import MemoryVectorStore
    from services.ingestion_worker.pipeline import index_document

    db = _seed(tmp_path, monkeypatch, "内容")
    with pytest.raises(ValueError):
        index_document(db, "t1", "d1", 2, embedder=HashEmbedder(32), store=MemoryVectorStore())


def test_pdf_page_intervals_are_saved_with_chunks(tmp_path, monkeypatch):
    from services.api.embeddings import HashEmbedder
    from services.api.vector_store import MemoryVectorStore
    from services.ingestion_worker import pipeline

    pages = ["第一页内容" * 120, "第二页内容" * 120]
    db = _seed(tmp_path, monkeypatch, "\n\n".join(pages))
    db.execute("UPDATE documents SET filename='manual.pdf',media_type='application/pdf' WHERE id='d1'")
    db.commit()
    monkeypatch.setattr(pipeline.object_storage, "read_object", lambda key: b"pdf")
    monkeypatch.setattr(pipeline, "extract_pdf_pages", lambda payload: pages)
    pipeline.index_document(db, "t1", "d1", 1, embedder=HashEmbedder(32), store=MemoryVectorStore())
    rows = db.execute("SELECT page_start,page_end FROM document_chunks ORDER BY chunk_index").fetchall()
    assert rows and rows[0]["page_start"] == 1
    assert rows[-1]["page_end"] == 2
    assert all(row["page_start"] == row["page_end"] for row in rows)
