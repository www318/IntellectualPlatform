from __future__ import annotations

import sys
import types
import uuid

TENANT = str(uuid.uuid4())
USER = str(uuid.uuid4())
KB = str(uuid.uuid4())
DOC = str(uuid.uuid4())


class _Method:
    delivery_tag = 1


class _Properties:
    def __init__(self, headers=None, message_id="m-1"):
        self.headers = headers or {}
        self.message_id = message_id


class _Channel:
    def __init__(self):
        self.published = []
        self.acked = []

    def basic_publish(self, exchange, routing_key, body, properties=None):
        self.published.append({"queue": routing_key, "properties": properties})

    def basic_ack(self, tag):
        self.acked.append(tag)


def _stub_pika(monkeypatch):
    class BasicProperties:
        def __init__(self, **kwargs):
            self.__dict__.update(kwargs)

    monkeypatch.setitem(sys.modules, "pika", types.SimpleNamespace(BasicProperties=BasicProperties))


def _worker(monkeypatch):
    from services.ingestion_worker import worker

    _stub_pika(monkeypatch)
    return worker


def test_success_acks_without_republish(monkeypatch):
    worker = _worker(monkeypatch)
    monkeypatch.setattr(worker, "handle_event", lambda event: "indexed")
    channel = _Channel()
    worker._event_callback(channel, _Method(), _Properties(), b'{"type":"ipx.document.uploaded.v1"}')
    assert channel.acked == [1] and channel.published == []


def test_transient_failure_republishes_to_retry(monkeypatch):
    worker = _worker(monkeypatch)
    monkeypatch.setattr(worker, "handle_event", lambda event: (_ for _ in ()).throw(RuntimeError("boom")))
    channel = _Channel()
    worker._event_callback(channel, _Method(), _Properties(), b'{"type":"x"}')
    assert channel.acked == [1]
    assert channel.published[0]["queue"] == worker.RETRY_QUEUE
    assert channel.published[0]["properties"].headers["x-ipx-retries"] == 1


def test_retry_budget_moves_event_to_dlq(monkeypatch):
    worker = _worker(monkeypatch)
    monkeypatch.setattr(worker, "handle_event", lambda event: (_ for _ in ()).throw(RuntimeError("boom")))
    channel = _Channel()
    worker._event_callback(channel, _Method(), _Properties({"x-ipx-retries": worker.MAX_RETRIES}), b'{"type":"x"}')
    assert channel.published[0]["queue"] == worker.DLQ_QUEUE
    assert "x-ipx-failure" in channel.published[0]["properties"].headers


def test_permanent_error_goes_straight_to_dlq(monkeypatch):
    worker = _worker(monkeypatch)
    monkeypatch.setattr(worker, "handle_event", lambda event: (_ for _ in ()).throw(worker.PermanentIngestionError("bad")))
    channel = _Channel()
    worker._event_callback(channel, _Method(), _Properties(), b'{"type":"x"}')
    assert channel.published[0]["queue"] == worker.DLQ_QUEUE


def test_invalid_json_goes_to_dlq(monkeypatch):
    worker = _worker(monkeypatch)
    channel = _Channel()
    worker._event_callback(channel, _Method(), _Properties(), b"not-json")
    assert channel.published[0]["queue"] == worker.DLQ_QUEUE and channel.acked == [1]


def test_handle_event_is_idempotent(tmp_path, monkeypatch):
    from services.api import database
    from services.api.embeddings import HashEmbedder
    from services.api.vector_store import MemoryVectorStore
    from services.ingestion_worker import pipeline, worker

    database.initialize()
    db = database.connect()
    db.execute("INSERT INTO tenants(id,name,slug) VALUES(?, 'T', ?)", (TENANT, TENANT))
    db.execute("INSERT INTO users(id,tenant_id,email,display_name,password_hash) VALUES(?,?,'u@e','U','h')", (USER, TENANT))
    db.execute("INSERT INTO knowledge_bases(id,tenant_id,name,created_by) VALUES(?,?,'KB',?)", (KB, TENANT, USER))
    db.execute(
        "INSERT INTO documents(id,tenant_id,knowledge_base_id,filename,media_type,content,byte_size,version,status,checksum,object_key,created_by) "
        "VALUES(?,?,?,'a.md','text/markdown','年假二十天',5,1,'queued','','k',?)",
        (DOC, TENANT, KB, USER),
    )
    db.commit()
    store, embedder = MemoryVectorStore(), HashEmbedder(16)
    monkeypatch.setattr(pipeline, "get_embedder", lambda: embedder)
    monkeypatch.setattr(pipeline, "get_vector_store", lambda: store)
    event = {"type": "ipx.document.uploaded.v1", "tenant_id": TENANT, "data": {"document_id": DOC, "version": 1}}
    assert worker.handle_event(event) == "indexed"
    assert worker.handle_event(event) == "done"
    assert db.execute("SELECT status FROM documents WHERE id=?", (DOC,)).fetchone()["status"] == "indexed"
