"""Connector Hub 服务层与 Data Sources API。"""
from __future__ import annotations

import asyncio
import json
import uuid

import pytest

from services.api import database
from services.connector_hub import repository, service


@pytest.fixture()
def tenant(tmp_path):
    from conftest import register_account

    account = register_account("Connector Tenant")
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


class _FakeVectorStore:
    def delete_document(self, tenant_id, document_id):
        pass


class _FakeLexicalStore:
    def delete_document(self, tenant_id, document_id):
        pass


def test_filesystem_sync_dispatches_ingestion_instead_of_blocking(tmp_path, tenant, monkeypatch):
    """dispatch 模式只写文档与 outbox，索引留给 ingestion-worker。"""
    account, db, kb_id = tenant
    monkeypatch.setenv("IPX_CONNECTOR_INGEST", "dispatch")
    (tmp_path / "handbook.md").write_text("员工年假十五天", encoding="utf-8")
    source = service.create_data_source(
        db, account["user"]["tenant_id"], account["user"]["id"],
        name="Local handbook", kind="filesystem",
        config={"root": str(tmp_path), "default_users": [account["user"]["id"]]},
        knowledge_base_id=kb_id,
    )

    result = service.run_sync(db, account["user"]["tenant_id"], source["id"])

    assert result.status == "succeeded"
    assert (result.report.discovered, result.report.added, result.report.failed) == (1, 1, 0)
    document = db.execute("SELECT id,status FROM documents").fetchone()
    assert document["status"] == "queued"
    event = db.execute(
        "SELECT event_type,aggregate_id,payload FROM outbox_events WHERE aggregate_id=?",
        (str(document["id"]),),
    ).fetchone()
    assert event["event_type"] == "ipx.document.uploaded.v1"
    payload = event["payload"]
    if isinstance(payload, str):
        payload = json.loads(payload)
    assert payload["document_id"] == str(document["id"]) and payload["version"] == 1
    assert db.execute("SELECT COUNT(*) AS c FROM document_chunks").fetchone()["c"] == 0


def test_filesystem_sync_creates_documents_records_and_handles_deletion(tmp_path, tenant, monkeypatch):
    account, db, kb_id = tenant
    monkeypatch.setenv("IPX_CONNECTOR_INGEST", "off")
    (tmp_path / "handbook.md").write_text("员工年假十五天", encoding="utf-8")
    source = service.create_data_source(
        db, account["user"]["tenant_id"], account["user"]["id"],
        name="Local handbook", kind="filesystem",
        config={"root": str(tmp_path), "default_groups": ["engineering"]},
        knowledge_base_id=kb_id,
    )

    first = service.run_sync(db, account["user"]["tenant_id"], source["id"])

    assert first.status == "succeeded"
    assert (first.report.discovered, first.report.added, first.report.failed) == (1, 1, 0)
    document = db.execute("SELECT id,filename,content,status,version FROM documents").fetchone()
    assert document["filename"] == "handbook.md"
    assert document["content"] == "员工年假十五天"
    assert document["status"] == "queued"
    records = repository.list_records(db, account["user"]["tenant_id"], source["id"])
    assert records[0]["external_id"] == "handbook.md"
    assert records[0]["acl"] == [{"subject_type": "group", "subject_id": "engineering", "permission": "read"}]
    assert db.execute("SELECT subject_id FROM document_acl").fetchone()["subject_id"] == "engineering"
    run = repository.list_runs(db, account["user"]["tenant_id"], source["id"])[0]
    assert run["status"] == "succeeded" and run["added"] == 1

    second = service.run_sync(db, account["user"]["tenant_id"], source["id"])
    assert second.report.added == 0 and second.report.skipped == 1
    assert db.execute("SELECT COUNT(*) AS c FROM documents").fetchone()["c"] == 1

    monkeypatch.setattr("services.api.vector_store.get_vector_store", lambda: _FakeVectorStore())
    monkeypatch.setattr("services.api.lexical_store.get_lexical_store", lambda: _FakeLexicalStore())
    (tmp_path / "handbook.md").unlink()
    third = service.run_sync(db, account["user"]["tenant_id"], source["id"])

    assert third.report.deleted == 1
    assert db.execute("SELECT COUNT(*) AS c FROM documents").fetchone()["c"] == 0
    assert repository.list_records(db, account["user"]["tenant_id"], source["id"]) == []
    assert repository.list_records(db, account["user"]["tenant_id"], source["id"], include_deleted=True)[0]["deleted_at"]


def test_paused_data_source_cannot_sync(tmp_path, tenant):
    account, db, kb_id = tenant
    source = service.create_data_source(
        db, account["user"]["tenant_id"], account["user"]["id"],
        name="Paused source", kind="filesystem", config={"root": str(tmp_path)},
        knowledge_base_id=kb_id,
    )
    service.update_data_source(db, account["user"]["tenant_id"], source["id"], status="paused")

    with pytest.raises(service.SyncSkipped):
        service.run_sync(db, account["user"]["tenant_id"], source["id"])


def test_sync_publishes_change_events(tmp_path, tenant, monkeypatch):
    import json

    from services.connector_hub.events import ConnectorEventPublisher

    account, db, kb_id = tenant
    monkeypatch.setenv("IPX_CONNECTOR_INGEST", "off")
    messages: list[tuple[str, bytes, str]] = []

    class Publisher:
        def publish(self, queue, body, message_id):
            messages.append((queue, body, message_id))

    (tmp_path / "event.md").write_text("事件内容", encoding="utf-8")
    source = service.create_data_source(
        db, account["user"]["tenant_id"], account["user"]["id"],
        name="Event source", kind="filesystem", config={"root": str(tmp_path)},
        knowledge_base_id=kb_id,
    )
    events = ConnectorEventPublisher(Publisher())
    service.run_sync(db, account["user"]["tenant_id"], source["id"], event_publisher=events)

    assert len(messages) == 1
    queue, body, message_id = messages[0]
    assert queue == "ipx.connector.document.changed.v1"
    event = json.loads(body)
    assert event["type"] == queue and event["id"] == message_id
    assert event["data"]["change_type"] == "added"
    assert event["data"]["external_id"] == "event.md"

    monkeypatch.setattr("services.api.vector_store.get_vector_store", lambda: _FakeVectorStore())
    monkeypatch.setattr("services.api.lexical_store.get_lexical_store", lambda: _FakeLexicalStore())
    (tmp_path / "event.md").unlink()
    service.run_sync(db, account["user"]["tenant_id"], source["id"], event_publisher=events)
    assert json.loads(messages[-1][1])["data"]["change_type"] == "deleted"


def test_temporal_activity_runs_the_same_sync(tmp_path, tenant, monkeypatch):
    from services.connector_hub.activities import sync_connector_data_source

    account, db, kb_id = tenant
    monkeypatch.setenv("IPX_CONNECTOR_INGEST", "off")
    (tmp_path / "wiki.md").write_text("流程制度", encoding="utf-8")
    source = service.create_data_source(
        db, account["user"]["tenant_id"], account["user"]["id"],
        name="Temporal source", kind="filesystem", config={"root": str(tmp_path)},
        knowledge_base_id=kb_id,
    )

    result = asyncio.run(sync_connector_data_source(account["user"]["tenant_id"], source["id"]))

    assert result["status"] == "succeeded"
    assert result["report"]["added"] == 1
    assert result["run_id"]


def test_sync_async_endpoint_queues_a_workflow(tmp_path, tenant, monkeypatch):
    from fastapi.testclient import TestClient
    from services.api.main import app
    from services.api.routers import data_sources as router

    account, db, kb_id = tenant
    source = service.create_data_source(
        db, account["user"]["tenant_id"], account["user"]["id"],
        name="Async source", kind="filesystem", config={"root": str(tmp_path)},
        knowledge_base_id=kb_id,
    )
    calls = []

    async def fake_start(tenant_id, data_source_id):
        calls.append((tenant_id, data_source_id))
        return "connector-sync-test"

    monkeypatch.setattr(router, "start_connector_sync", fake_start)
    headers = {"Authorization": f"Bearer {account['access_token']}"}
    with TestClient(app) as client:
        response = client.post(f"/api/data-sources/{source['id']}/sync-async", headers=headers)
    assert response.status_code == 202
    assert response.json()["workflow_id"] == "connector-sync-test"
    assert calls == [(account["user"]["tenant_id"], source["id"])]


def test_sync_endpoint_can_default_to_async(monkeypatch, tenant):
    from fastapi.testclient import TestClient
    from services.api.main import app
    from services.api.routers import data_sources as router

    account, db, kb_id = tenant
    source = service.create_data_source(
        db, account["user"]["tenant_id"], account["user"]["id"],
        name="Async default", kind="filesystem", config={"root": "/tmp"},
        knowledge_base_id=kb_id,
    )

    async def fake_start(tenant_id, data_source_id):
        return "connector-sync-default"

    monkeypatch.setattr(router, "start_connector_sync", fake_start)
    monkeypatch.setenv("IPX_CONNECTOR_SYNC_MODE", "async")
    headers = {"Authorization": f"Bearer {account['access_token']}"}
    with TestClient(app) as client:
        response = client.post(f"/api/data-sources/{source['id']}/sync", headers=headers)
    assert response.status_code == 202
    assert response.json()["workflow_id"] == "connector-sync-default"


def test_data_sources_page_is_served(monkeypatch):
    from fastapi.testclient import TestClient
    from services.api.main import app

    with TestClient(app) as client:
        response = client.get("/data-sources")
    assert response.status_code == 200
    assert "IPX Data Sources" in response.text
    assert "/api/data-sources" in response.text
    assert "/api/oauth/connections" in response.text


def test_data_source_api_end_to_end(tmp_path, monkeypatch):
    from conftest import register_account
    from fastapi.testclient import TestClient
    from services.api.main import app

    monkeypatch.setenv("IPX_CONNECTOR_INGEST", "off")
    account = register_account("API Connector Tenant")
    tenant_id = account["user"]["tenant_id"]
    db = database.connect(tenant_id)
    kb_id = str(uuid.uuid4())
    db.execute(
        "INSERT INTO knowledge_bases(id,tenant_id,name,created_by) VALUES(?,?,'API KB',?)",
        (kb_id, tenant_id, account["user"]["id"]),
    )
    db.commit()
    (tmp_path / "policy.md").write_text("报销期限三十天", encoding="utf-8")
    headers = {"Authorization": f"Bearer {account['access_token']}"}

    with TestClient(app) as client:
        created = client.post("/api/data-sources", headers=headers, json={
            "name": "API filesystem",
            "kind": "filesystem",
            "config": {"root": str(tmp_path)},
            "knowledge_base_id": kb_id,
            "sync_mode": "incremental",
            "schedule": "manual",
        })
        assert created.status_code == 201, created.text
        source_id = created.json()["id"]
        assert created.json()["resource_count"] == 0
        assert created.json()["checkpoint_cursor"] == ""

        synced = client.post(f"/api/data-sources/{source_id}/sync", headers=headers)
        assert synced.status_code == 200, synced.text
        assert synced.json()["report"]["added"] == 1

        listed = client.get("/api/data-sources", headers=headers)
        assert listed.status_code == 200 and listed.json()[0]["resource_count"] == 1
        records = client.get(f"/api/data-sources/{source_id}/records", headers=headers)
        assert records.json()[0]["external_id"] == "policy.md"

        paused = client.patch(f"/api/data-sources/{source_id}", headers=headers, json={"status": "paused"})
        assert paused.status_code == 200 and paused.json()["status"] == "paused"
        blocked = client.post(f"/api/data-sources/{source_id}/sync", headers=headers)
        assert blocked.status_code == 409

        other = register_account("Other Connector Tenant")
        other_headers = {"Authorization": f"Bearer {other['access_token']}"}
        assert client.get(f"/api/data-sources/{source_id}", headers=other_headers).status_code == 404
        assert client.get("/api/data-sources", headers=other_headers).json() == []

        deleted = client.delete(f"/api/data-sources/{source_id}", headers=headers)
        assert deleted.status_code == 204
        assert client.get(f"/api/data-sources/{source_id}", headers=headers).status_code == 404
