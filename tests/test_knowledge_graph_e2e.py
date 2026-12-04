"""KG-11 E2E：构建 → 查询 → ACL 撤销 → 重建一致性。"""
from __future__ import annotations

import uuid

import pytest
from fastapi.testclient import TestClient

from conftest import issue_token, register_account
from services.api import database
from services.api.document_acl import replace_document_acl
from services.api.main import app
from services.knowledge_graph import builder


@pytest.fixture()
def tenant(monkeypatch):
    from packages.connector_hub.models import AclEntry

    monkeypatch.setenv("IPX_GRAPH_ENABLED", "true")
    monkeypatch.setenv("IPX_CONTEXT_FACTS", "true")

    account = register_account("KG E2E Tenant")
    tenant_id = account["user"]["tenant_id"]
    owner = account["user"]["id"]
    member = str(uuid.uuid4())
    other = str(uuid.uuid4())
    db = database.connect(tenant_id)
    for user_id, label in ((member, "Member"), (other, "Other")):
        db.execute(
            "INSERT INTO users(id,tenant_id,email,display_name,password_hash) "
            "VALUES(?,?,?,?,'h')",
            (user_id, tenant_id, f"{label.lower()}-{user_id[:8]}@example.test", label),
        )
    kb_id = str(uuid.uuid4())
    db.execute(
        "INSERT INTO knowledge_bases(id,tenant_id,name,created_by) VALUES(?,?,'KB',?)",
        (kb_id, tenant_id, owner),
    )
    document_id = str(uuid.uuid4())
    content = "张三负责 IPX 项目，自 2025 年 1 月起。"
    db.execute(
        "INSERT INTO documents(id,tenant_id,knowledge_base_id,filename,media_type,content,byte_size,"
        "version,status,checksum,created_by) "
        "VALUES(?,?,?,'e2e.md','text/markdown',?,?,1,'indexed',?,?)",
        (document_id, tenant_id, kb_id, content, len(content.encode()), uuid.uuid4().hex, owner),
    )
    db.commit()
    yield {
        "account": account, "db": db, "tenant_id": tenant_id, "owner": owner,
        "member": member, "other": other, "kb_id": kb_id, "document_id": document_id,
        "content": content,
        "headers": {"Authorization": f"Bearer {account['access_token']}"},
        "member_headers": {"Authorization": f"Bearer {issue_token(member, tenant_id)}"},
    }
    db.close()


def _build(graph) -> dict:
    tenant_id, db = graph["tenant_id"], graph["db"]
    key = builder.build_idempotency_key(graph["document_id"], 1)
    state = builder.claim_build_job(tenant_id, graph["document_id"], 1, idempotency_key=key)
    if state != "claimed":
        return {"skipped": state}
    result = builder.build_document_graph(db, tenant_id, graph["document_id"], 1)
    builder.finish_build_job(
        tenant_id, key, processed_count=result["entities"] + result["facts"],
    )
    return result


def test_build_query_acl_and_rebuild_consistency(tenant):
    from packages.connector_hub.models import AclEntry

    db, tenant_id = tenant["db"], tenant["tenant_id"]
    result = _build(tenant)
    assert result["entities"] >= 2 and result["facts"] == 1

    entity = db.execute(
        "SELECT id FROM entities WHERE tenant_id=? AND name='张三'", (tenant_id,),
    ).fetchone()
    center = str(entity["id"])

    with TestClient(app) as client:
        overview = client.get("/api/knowledge-graph/overview", headers=tenant["headers"]).json()
        assert overview["entities"]["total"] >= 2
        assert overview["relationships"]["total"] == 1

        subgraph = client.get(
            f"/api/knowledge-graph/subgraph?center={center}", headers=tenant["headers"],
        ).json()
        assert {node["label"] for node in subgraph["nodes"]} >= {"张三", "IPX 项目"}

        relations = db.execute(
            "SELECT id FROM entity_relations WHERE tenant_id=?", (tenant_id,),
        ).fetchall()
        relationship_id = str(relations[0]["id"])
        detail = client.get(
            f"/api/knowledge-graph/relationships/{relationship_id}", headers=tenant["headers"],
        ).json()
        assert [item["document"]["filename"] for item in detail["evidence"]] == ["e2e.md"]

        # 重建同一版本必须幂等：不新增实体/关系，任务已 COMPLETED。
        assert _build(tenant) == {"skipped": "done"}
        snapshot = client.get("/api/knowledge-graph/overview", headers=tenant["headers"]).json()
        assert snapshot["entities"]["total"] == overview["entities"]["total"]
        assert snapshot["relationships"]["total"] == 1
        job = db.execute(
            "SELECT status,processed_count FROM kg_build_jobs WHERE tenant_id=?",
            (tenant_id,),
        ).fetchone()
        assert job["status"] == "COMPLETED" and int(job["processed_count"]) > 0

        # 撤销普通成员对来源文档的可见性后，查询立即 fail-closed。
        replace_document_acl(db, tenant_id, tenant["document_id"], [AclEntry("user", tenant["other"])])
        assert client.get(
            "/api/knowledge-graph/overview", headers=tenant["member_headers"],
        ).json()["entities"]["total"] == 0
        assert client.get(
            f"/api/knowledge-graph/subgraph?center={center}", headers=tenant["member_headers"],
        ).status_code == 404
        assert client.get(
            f"/api/knowledge-graph/relationships/{relationship_id}",
            headers=tenant["member_headers"],
        ).status_code == 404
