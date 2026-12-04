"""KG-07 Graph Query API：ACL 预过滤、子图、路径、时间与分页。"""
from __future__ import annotations

import uuid

import pytest
from fastapi.testclient import TestClient

from conftest import issue_token, register_account
from services.api import database, graph_acl
from services.api.context_facts import extract_and_store
from services.api.document_acl import replace_document_acl
from services.api.main import app

PUBLIC_CONTENT = "张三负责 IPX 项目，自 2025 年 1 月起。"
SECRET_CONTENT = "王五负责 黑匣项目，自 2025 年 7 月起。"


@pytest.fixture()
def graph():
    from packages.connector_hub.models import AclEntry

    account = register_account("KG Query Tenant")
    tenant_id = account["user"]["tenant_id"]
    admin = account["user"]["id"]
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
        (kb_id, tenant_id, admin),
    )
    db.commit()

    def document(content: str, filename: str) -> str:
        document_id = str(uuid.uuid4())
        db.execute(
            "INSERT INTO documents(id,tenant_id,knowledge_base_id,filename,media_type,content,byte_size,"
            "version,status,checksum,created_by) "
            "VALUES(?,?,?,?,'text/markdown',?,?,1,'indexed',?,?)",
            (document_id, tenant_id, kb_id, filename, content, len(content.encode()),
             uuid.uuid4().hex, admin),
        )
        db.commit()
        extract_and_store(db, tenant_id, document_id, content)
        return document_id

    public = document(PUBLIC_CONTENT, "public.md")
    secret = document(SECRET_CONTENT, "secret.md")
    replace_document_acl(db, tenant_id, secret, [AclEntry("user", other)])

    def entity_id(name: str) -> str:
        row = db.execute(
            "SELECT id FROM entities WHERE tenant_id=? AND name=?", (tenant_id, name),
        ).fetchone()
        return str(row["id"])

    def relation_id(source: str, target: str) -> str:
        row = db.execute(
            "SELECT r.id FROM entity_relations r "
            "JOIN entities s ON s.id=r.source_entity_id AND s.tenant_id=r.tenant_id "
            "JOIN entities o ON o.id=r.target_entity_id AND o.tenant_id=r.tenant_id "
            "WHERE r.tenant_id=? AND s.name=? AND o.name=?",
            (tenant_id, source, target),
        ).fetchone()
        return str(row["id"])

    yield {
        "account": account, "db": db, "tenant_id": tenant_id, "admin": admin,
        "member": member, "public": public, "secret": secret,
        "entity_id": entity_id, "relation_id": relation_id,
        "admin_headers": {"Authorization": f"Bearer {account['access_token']}"},
        "member_headers": {"Authorization": f"Bearer {issue_token(member, tenant_id)}"},
    }
    db.close()


def test_overview_and_entity_search_follow_acl(graph):
    tenant_id = graph["tenant_id"]
    with TestClient(app) as client:
        member = client.get("/api/knowledge-graph/overview", headers=graph["member_headers"])
        assert member.status_code == 200, member.text
        assert member.json()["entities"]["total"] == 2
        assert member.json()["relationships"]["total"] == 1

        owner = client.get("/api/knowledge-graph/overview", headers=graph["admin_headers"])
        assert owner.json()["entities"]["total"] == 4
        assert owner.json()["relationships"]["total"] == 2

        secret_entity = graph["entity_id"]("王五")
        assert client.get(
            f"/api/knowledge-graph/entities/{secret_entity}", headers=graph["member_headers"],
        ).status_code == 404
        assert client.get(
            f"/api/knowledge-graph/entities/{secret_entity}", headers=graph["admin_headers"],
        ).status_code == 200

        found = client.get(
            "/api/knowledge-graph/entities?q=张", headers=graph["member_headers"],
        ).json()
        assert [item["name"] for item in found["items"]] == ["张三"]

        by_source = client.get(
            f"/api/knowledge-graph/entities?source_document_id={graph['public']}",
            headers=graph["member_headers"],
        ).json()
        assert {item["name"] for item in by_source["items"]} == {"张三", "IPX 项目"}
        assert by_source["total"] == 2

        assert client.get(
            "/api/knowledge-graph/entities?source_document_id=not-a-uuid",
            headers=graph["member_headers"],
        ).status_code == 422
        assert client.get(
            "/api/knowledge-graph/entities?entity_type=term&limit=1&offset=1",
            headers=graph["member_headers"],
        ).json()["total"] == 2


def test_entity_detail_neighbors_temporal_and_relationship(graph):
    tenant_id, db = graph["tenant_id"], graph["db"]
    zhang = graph["entity_id"]("张三")
    relation = graph["relation_id"]("张三", "IPX 项目")
    member = graph["member_headers"]

    with TestClient(app) as client:
        detail = client.get(f"/api/knowledge-graph/entities/{zhang}", headers=member)
        assert detail.status_code == 200, detail.text
        body = detail.json()
        assert body["aliases"] is not None
        assert [item["filename"] for item in body["sources"]] == ["public.md"]
        assert body["relationship_count"] == 1

        neighbors = client.get(
            f"/api/knowledge-graph/entities/{zhang}/neighbors", headers=member,
        ).json()
        assert neighbors["total"] == 1
        item = neighbors["items"][0]
        assert item["direction"] == "out"
        assert item["node"]["label"] == "IPX 项目"
        assert item["relationship"]["type"] == "RESPONSIBLE_FOR"

        relationship = client.get(
            f"/api/knowledge-graph/relationships/{relation}", headers=member,
        )
        assert relationship.status_code == 200, relationship.text
        assert relationship.json()["source"]["label"] == "张三"
        assert [e["document"]["filename"] for e in relationship.json()["evidence"]] == ["public.md"]

        db.execute(
            "UPDATE entity_relations SET valid_from='2025-01-01T00:00:00Z',"
            "valid_to='2025-02-01T00:00:00Z' WHERE tenant_id=? AND id=?",
            (tenant_id, relation),
        )
        db.commit()
        before = client.get(
            f"/api/knowledge-graph/entities/{zhang}/neighbors?as_of=2024-12-31T00:00:00Z",
            headers=member,
        ).json()
        assert before["total"] == 0
        during = client.get(
            f"/api/knowledge-graph/entities/{zhang}/neighbors?as_of=2025-01-15T00:00:00Z",
            headers=member,
        ).json()
        assert during["total"] == 1


def test_subgraph_and_paths_respect_depth_and_acl(graph):
    zhang = graph["entity_id"]("张三")
    ipx = graph["entity_id"]("IPX 项目")
    wang = graph["entity_id"]("王五")
    member = graph["member_headers"]

    with TestClient(app) as client:
        subgraph = client.get(
            f"/api/knowledge-graph/subgraph?center={zhang}&depth=2", headers=member,
        )
        assert subgraph.status_code == 200, subgraph.text
        payload = subgraph.json()
        assert {node["label"] for node in payload["nodes"]} == {"张三", "IPX 项目"}
        assert len(payload["edges"]) == 1
        assert payload["truncated"] is False

        filtered = client.get(
            f"/api/knowledge-graph/subgraph?center={zhang}&depth=2&entity_type=PERSON",
            headers=member,
        ).json()
        # 中心节点保留，其余类型不匹配的节点与其边都不参与。
        assert [node["label"] for node in filtered["nodes"]] == ["张三"]
        assert filtered["edges"] == []

        paths = client.get(
            f"/api/knowledge-graph/paths?from={zhang}&to={ipx}", headers=member,
        )
        assert paths.status_code == 200, paths.text
        assert paths.json()["paths"][0]["length"] == 1
        assert [node["label"] for node in paths.json()["paths"][0]["nodes"]] == ["张三", "IPX 项目"]

        assert client.get(
            f"/api/knowledge-graph/paths?from={zhang}&to={wang}", headers=member,
        ).status_code == 404
        assert client.get(
            f"/api/knowledge-graph/subgraph?center={wang}", headers=member,
        ).status_code == 404
        assert client.get(
            "/api/knowledge-graph/paths?from=oops&to=oops", headers=member,
        ).status_code == 422


def test_evidence_builds_and_audit_surfaces(graph):
    tenant_id, db = graph["tenant_id"], graph["db"]
    relation = graph["relation_id"]("张三", "IPX 项目")
    evidence = db.execute(
        "SELECT id FROM entity_relation_evidence WHERE tenant_id=? AND relation_id=?",
        (tenant_id, relation),
    ).fetchone()
    evidence_id = str(evidence["id"])
    secret_relation = graph["relation_id"]("王五", "黑匣项目")

    db.execute(
        "INSERT INTO kg_build_jobs(id,tenant_id,document_id,document_version,idempotency_key) "
        "VALUES(?,?,?,1,'build-1')",
        (str(uuid.uuid4()), tenant_id, graph["public"]),
    )
    db.commit()
    graph_acl.recalculate_visibility(db, tenant_id, actor_id=graph["admin"], reason="query test")

    with TestClient(app) as client:
        assert client.get(
            f"/api/knowledge-graph/evidence/{evidence_id}", headers=graph["member_headers"],
        ).json()["document"]["filename"] == "public.md"

        secret_evidence = db.execute(
            "SELECT id FROM entity_relation_evidence WHERE tenant_id=? AND relation_id=?",
            (tenant_id, secret_relation),
        ).fetchone()
        assert client.get(
            f"/api/knowledge-graph/evidence/{secret_evidence['id']}",
            headers=graph["member_headers"],
        ).status_code == 404

        assert client.get(
            "/api/knowledge-graph/builds", headers=graph["member_headers"],
        ).status_code == 403
        builds = client.get("/api/knowledge-graph/builds", headers=graph["admin_headers"])
        assert builds.status_code == 200, builds.text
        assert builds.json()["total"] == 1
        build_id = builds.json()["items"][0]["id"]
        assert client.get(
            f"/api/knowledge-graph/builds/{build_id}", headers=graph["admin_headers"],
        ).status_code == 200

        assert client.get(
            "/api/knowledge-graph/audit", headers=graph["member_headers"],
        ).status_code == 403
        audit = client.get(
            "/api/knowledge-graph/audit?action=knowledge_graph.acl.recalculate",
            headers=graph["admin_headers"],
        )
        assert audit.status_code == 200, audit.text
        assert audit.json()["total"] == 1
