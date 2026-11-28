from __future__ import annotations

import uuid

TENANT = str(uuid.uuid4())
USER = str(uuid.uuid4())
KB = str(uuid.uuid4())
DOC = str(uuid.uuid4())


def _seed(tmp_path, monkeypatch):
    from services.api import database

    database.initialize()
    db = database.connect()
    db.execute("INSERT INTO tenants(id,name,slug) VALUES(?, 'T', ?)", (TENANT, TENANT))
    db.execute("INSERT INTO users(id,tenant_id,email,display_name,password_hash) VALUES(?,?,'u@e','U','h')", (USER, TENANT))
    db.execute("INSERT INTO knowledge_bases(id,tenant_id,name,created_by) VALUES(?,?,'KB',?)", (KB, TENANT, USER))
    db.execute(
        "INSERT INTO documents(id,tenant_id,knowledge_base_id,filename,media_type,content,byte_size,version,status,checksum,object_key,created_by) "
        "VALUES(?,?,?,'a.md','text/markdown','年假二十天',5,1,'queued',?,?,?)",
        (DOC, TENANT, KB, "a" * 64, f"{TENANT}/{KB}/{DOC}/v1/a.md", USER),
    )
    db.commit()
    row = db.execute("SELECT * FROM documents WHERE id=?", (DOC,)).fetchone()
    return db, row


def test_async_dispatch_queues_and_publishes(tmp_path, monkeypatch):
    from services.api.routers import common

    db, row = _seed(tmp_path, monkeypatch)
    monkeypatch.setattr(common, "ingestion_mode", lambda: "async")
    events = []
    monkeypatch.setattr(common, "publish_uploaded", lambda event: events.append(event))
    assert common.dispatch_ingestion(db, TENANT, row) == "queued"
    assert events and events[0]["data"]["document_id"] == DOC
    assert events[0]["type"] == "ipx.document.uploaded.v1"
    assert db.execute("SELECT status FROM documents WHERE id=?", (DOC,)).fetchone()["status"] == "queued"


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
        common.dispatch_ingestion(db, TENANT, row)
    failed = db.execute("SELECT status,index_error FROM documents WHERE id=?", (DOC,)).fetchone()
    assert failed["status"] == "failed" and "unavailable" in failed["index_error"]


def test_sync_dispatch_indexes_inline(tmp_path, monkeypatch):
    from services.api.routers import common

    db, row = _seed(tmp_path, monkeypatch)
    monkeypatch.setattr(common, "ingestion_mode", lambda: "sync")
    calls = []
    monkeypatch.setattr(common, "index_document", lambda db, tenant, doc, version: calls.append((tenant, doc, version)) or 1)
    assert common.dispatch_ingestion(db, TENANT, row) == "indexed"
    assert calls == [(TENANT, DOC, 1)]
