"""Vector drift must be detected and repaired without losing retrievable data."""
from __future__ import annotations

import uuid

from services.api import database
from services.api.vector_store import MemoryVectorStore, VectorPoint, point_id
from services.ingestion_worker import reconcile


TENANT = str(uuid.uuid4())
USER = str(uuid.uuid4())
KB = str(uuid.uuid4())
DOC = str(uuid.uuid4())


class RecordingPublisher:
    def __init__(self, fail: bool = False) -> None:
        self.events: list[dict] = []
        self.fail = fail

    def __call__(self, event):
        if self.fail:
            raise RuntimeError("broker down")
        self.events.append(event)


def _db(tmp_path, monkeypatch):
    database.initialize()
    connection = database.connect()
    connection.execute("INSERT INTO tenants(id,name,slug) VALUES(?,?,?)", (TENANT, "T", TENANT))
    connection.execute(
        "INSERT INTO users(id,tenant_id,email,display_name,password_hash) VALUES(?,?,'a@b.c','A','x')", (USER, TENANT)
    )
    connection.execute(
        "INSERT INTO knowledge_bases(id,tenant_id,name,created_by) VALUES(?,?,'KB',?)", (KB, TENANT, USER)
    )
    connection.commit()
    return connection


def _document(connection, document_id: str, chunks: int, *, version: int = 1, status: str = "indexed") -> None:
    connection.execute(
        "INSERT INTO documents(id,tenant_id,knowledge_base_id,filename,media_type,content,byte_size,version,status,"
        "checksum,object_key,created_by,chunk_count) VALUES(?,?,?,'f.txt','text/plain','x',1,?,?,'c','k',?,?)",
        (document_id, TENANT, KB, version, status, USER, chunks),
    )
    for index in range(chunks):
        connection.execute(
            "INSERT INTO document_chunks(id,tenant_id,knowledge_base_id,document_id,version,chunk_index,text) "
            "VALUES(?,?,?,?,?,?,'text')",
            (str(uuid.uuid4()), TENANT, KB, document_id, version, index),
        )
    connection.commit()


def _store(document_id: str, indexes: list[int], *, version: int = 1, dim: int = 3) -> MemoryVectorStore:
    store = MemoryVectorStore()
    store.ensure(dim)
    store.upsert(TENANT, [
        VectorPoint(
            id=point_id(document_id, version, index),
            vector=[0.1, 0.2, 0.3],
            payload={"tenant_id": TENANT, "knowledge_base_id": KB, "document_id": document_id,
                     "version": version, "chunk_index": index},
        )
        for index in indexes
    ])
    return store


def test_consistent_state_reports_no_drift(tmp_path, monkeypatch):
    connection = _db(tmp_path, monkeypatch)
    _document(connection, DOC, chunks=3)

    report = reconcile.check_drift(connection, _store(DOC, [0, 1, 2]))

    assert report.consistent
    assert report.expected == 3
    assert report.actual == 3


def test_orphan_vectors_are_detected_and_deleted(tmp_path, monkeypatch):
    connection = _db(tmp_path, monkeypatch)
    _document(connection, DOC, chunks=2)
    store = _store(DOC, [0, 1])
    # A point whose chunk rows no longer exist (document deleted while Qdrant was down).
    store.upsert(TENANT, [VectorPoint(id=point_id("gone", 1, 0), vector=[0.1, 0.2, 0.3],
                                    payload={"tenant_id": TENANT})])

    summary = reconcile.run_once(connection, store)

    assert summary["orphans"] == 1
    assert summary["deleted"] == 1
    assert summary["missing"] == 0
    assert point_id("gone", 1, 0) not in store.all_point_ids(TENANT)


def test_missing_vectors_requeue_the_document(tmp_path, monkeypatch):
    connection = _db(tmp_path, monkeypatch)
    _document(connection, DOC, chunks=3)
    store = _store(DOC, [0, 2])  # chunk 1 never made it to Qdrant
    publisher = RecordingPublisher()

    summary = reconcile.run_once(connection, store, publisher=publisher)

    assert summary["missing"] == 1
    assert summary["requeued_documents"] == [DOC]
    assert len(publisher.events) == 1
    event = publisher.events[0]
    assert event["type"] == "ipx.document.uploaded.v1"
    assert event["data"] == {"document_id": DOC, "knowledge_base_id": KB,
                             "object_key": "k", "sha256": "c", "version": 1}
    document = connection.execute("SELECT status,index_error FROM documents WHERE id=?", (DOC,)).fetchone()
    assert document["status"] == "pending"
    assert "drift" in document["index_error"]
    job = connection.execute("SELECT status,idempotency_key FROM ingestion_jobs WHERE document_id=?", (DOC,)).fetchone()
    assert job["status"] == "queued"
    assert job["idempotency_key"] == f"{DOC}:1"


def test_unreachable_broker_leaves_the_document_untouched(tmp_path, monkeypatch):
    """If the event cannot be published, the document must stay as it was."""
    connection = _db(tmp_path, monkeypatch)
    _document(connection, DOC, chunks=3)
    store = _store(DOC, [0, 2])

    summary = reconcile.run_once(connection, store, publisher=RecordingPublisher(fail=True))

    assert summary["requeued_documents"] == []
    document = connection.execute("SELECT status FROM documents WHERE id=?", (DOC,)).fetchone()
    assert document["status"] == "indexed"
    jobs = connection.execute("SELECT COUNT(*) AS n FROM ingestion_jobs").fetchone()
    assert jobs["n"] == 0


def test_stale_versions_are_not_treated_as_missing(tmp_path, monkeypatch):
    """Only the current version of an indexed document is served, so only it counts."""
    connection = _db(tmp_path, monkeypatch)
    _document(connection, DOC, chunks=2, version=2)
    # A leftover row from version 1 keeps existing in PostgreSQL but has no vector.
    connection.execute(
        "INSERT INTO document_chunks(id,tenant_id,knowledge_base_id,document_id,version,chunk_index,text) "
        "VALUES(?,?,?,?,1,0,'old')",
        (str(uuid.uuid4()), TENANT, KB, DOC),
    )
    connection.commit()

    report = reconcile.check_drift(connection, _store(DOC, [0, 1], version=2))

    assert report.consistent
    assert report.missing == []


def test_chunks_of_a_reindexing_document_are_never_treated_as_orphans(tmp_path, monkeypatch):
    """A transient 'pending' status must not cause the vectors to be deleted."""
    connection = _db(tmp_path, monkeypatch)
    _document(connection, DOC, chunks=2, status="pending")
    store = _store(DOC, [0, 1])

    report = reconcile.check_drift(connection, store)

    assert report.expected == 2
    assert report.consistent
    assert point_id(DOC, 1, 0) in store.all_point_ids(TENANT)


def test_vectors_of_a_deleted_document_are_orphans(tmp_path, monkeypatch):
    connection = _db(tmp_path, monkeypatch)
    _document(connection, DOC, chunks=2)
    store = _store(DOC, [0, 1])
    connection.execute("DELETE FROM document_chunks WHERE document_id=?", (DOC,))
    connection.execute("DELETE FROM documents WHERE id=?", (DOC,))
    connection.commit()

    report = reconcile.check_drift(connection, store)

    assert report.expected == 0
    assert len(report.orphan_ids) == 2


def test_repair_can_be_disabled_to_report_only(tmp_path, monkeypatch):
    connection = _db(tmp_path, monkeypatch)
    _document(connection, DOC, chunks=2)
    store = _store(DOC, [0, 1])
    store.upsert(TENANT, [VectorPoint(id=point_id("gone", 1, 0), vector=[0.1, 0.2, 0.3],
                                     payload={"tenant_id": TENANT})])

    summary = reconcile.run_once(connection, store, repair_drift=False)

    assert summary["orphans"] == 1
    assert summary["deleted"] == 0
    assert point_id("gone", 1, 0) in store.all_point_ids(TENANT)
