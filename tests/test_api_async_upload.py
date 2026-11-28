from __future__ import annotations


def _seed(tmp_path, monkeypatch):
    from services.api import database

    monkeypatch.setattr(database, "DB_PATH", str(tmp_path / "async.db"))
    database.initialize()
    db = database.connect()
    db.execute("INSERT INTO tenants(id,name,slug) VALUES('t1','T','t')")
    db.execute("INSERT INTO users(id,tenant_id,email,display_name,password_hash) VALUES('u1','t1','u@e','U','h')")
    db.execute("INSERT INTO knowledge_bases(id,tenant_id,name) VALUES('kb1','t1','KB')")
    db.execute(
        "INSERT INTO documents(id,tenant_id,knowledge_base_id,filename,media_type,content,byte_size,version,status,checksum,object_key,created_by) "
        "VALUES('d1','t1','kb1','a.md','text/markdown','年假二十天',5,1,'queued',?,?,'u1')",
        ("a" * 64, "t1/kb1/d1/v1/a.md"),
    )
    db.commit()
    row = db.execute("SELECT * FROM documents WHERE id='d1'").fetchone()
    return db, row


def test_async_dispatch_queues_and_publishes(tmp_path, monkeypatch):
    from services.api.routers import common

    db, row = _seed(tmp_path, monkeypatch)
    monkeypatch.setattr(common, "ingestion_mode", lambda: "async")
    events = []
    monkeypatch.setattr(common, "publish_uploaded", lambda event: events.append(event))
    assert common.dispatch_ingestion(db, "t1", row) == "queued"
    assert events and events[0]["data"]["document_id"] == "d1"
    assert events[0]["type"] == "ipx.document.uploaded.v1"
    assert db.execute("SELECT status FROM documents WHERE id='d1'").fetchone()["status"] == "queued"


def test_async_dispatch_publish_failure_marks_failed(tmp_path, monkeypatch):
    import pytest
    from fastapi import HTTPException
    from services.api.routers import common

    db, row = _seed(tmp_path, monkeypatch)
    monkeypatch.setattr(common, "ingestion_mode", lambda: "async")

    def boom(event):
        raise RuntimeError("rabbit down")

    monkeypatch.setattr(common, "publish_uploaded", boom)
    with pytest.raises(HTTPException):
        common.dispatch_ingestion(db, "t1", row)
    failed = db.execute("SELECT status,index_error FROM documents WHERE id='d1'").fetchone()
    assert failed["status"] == "failed" and "unavailable" in failed["index_error"]


def test_sync_dispatch_indexes_inline(tmp_path, monkeypatch):
    from services.api.routers import common

    db, row = _seed(tmp_path, monkeypatch)
    monkeypatch.setattr(common, "ingestion_mode", lambda: "sync")
    calls = []
    monkeypatch.setattr(common, "index_document", lambda db, tenant, doc, version: calls.append((tenant, doc, version)) or 1)
    assert common.dispatch_ingestion(db, "t1", row) == "indexed"
    assert calls == [("t1", "d1", 1)]
