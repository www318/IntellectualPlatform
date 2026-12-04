"""KG-13-02 Memory Entity Mapping：解析、映射闭环、跨租户与 ACL。

使用真实 PostgreSQL（conftest 自动建库并执行迁移）。
"""
from __future__ import annotations

import hashlib
import uuid

import pytest
from fastapi.testclient import TestClient

from conftest import issue_token, register_account
from services.api import database
from services.api.document_acl import replace_document_acl
from services.api.main import app
from services.knowledge_graph.memory_integration import repository
from services.knowledge_graph.memory_integration.errors import (
    EntityUnavailableError,
    InvalidTransitionError,
    MemoryUnavailableError,
)
from services.knowledge_graph.memory_integration.mapping_service import (
    MemoryEntityMappingService,
)

service = MemoryEntityMappingService()


@pytest.fixture()
def graph():
    from packages.connector_hub.models import AclEntry

    account = register_account("KG13 Mapping")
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
    db.commit()

    def document(filename: str, content: str) -> str:
        document_id = str(uuid.uuid4())
        db.execute(
            "INSERT INTO documents(id,tenant_id,knowledge_base_id,filename,media_type,object_key,"
            "version,status,content,checksum,created_by,chunk_count) "
            "VALUES(?,?,?,?,'text/markdown',?,'1','indexed',?,'',?,1)",
            (document_id, tenant_id, kb_id, filename, f"key-{document_id}", content, owner),
        )
        return document_id

    def entity(name: str, *, entity_type: str = "term", status: str = "ACTIVE", merged_into=None) -> str:
        entity_id = str(uuid.uuid4())
        db.execute(
            "INSERT INTO entities(id,tenant_id,name,entity_type,status,merged_into_id) "
            "VALUES(?,?,?,?,?,?)",
            (entity_id, tenant_id, name, entity_type, status, merged_into),
        )
        return entity_id

    def mention(document_id: str, entity_id: str) -> None:
        db.execute(
            "INSERT INTO document_entities(tenant_id,document_id,entity_id,weight) VALUES(?,?,?,1.0)",
            (tenant_id, document_id, entity_id),
        )

    def memory(user_id: str, content: str, *, kind: str = "project") -> str:
        memory_id = str(uuid.uuid4())
        db.execute(
            "INSERT INTO agent_memories(id,tenant_id,user_id,kind,content,content_hash,"
            "confidence,source,status) VALUES(?,?,?,?,?,?,0.8,'explicit','active')",
            (
                memory_id, tenant_id, user_id, kind, content,
                hashlib.sha256(content.encode()).hexdigest(),
            ),
        )
        return memory_id

    public = document("public.md", "张三负责 IPX 项目。")
    secret = document("secret.md", "黑匣项目的负责人是王五。")

    ipx = entity("IPX 项目")
    ipx_dup = entity("IPX 项目", entity_type="project")
    zhang = entity("张三")
    retired = entity("旧系统", status="RETIRED")
    merged = entity("IPX平台旧称", status="MERGED", merged_into=ipx)
    hidden = entity("黑匣项目")
    rust = entity("Rust")
    for node in (ipx, ipx_dup, zhang, rust):
        mention(public, node)
    mention(secret, hidden)
    db.execute(
        "INSERT INTO entity_aliases(tenant_id,alias,entity_id,status) VALUES(?,?,?,'APPROVED')",
        (tenant_id, "IPX平台", ipx),
    )
    replace_document_acl(db, tenant_id, secret, [AclEntry("user", other)])

    memories = {
        "owner_ipx": memory(owner, "张三负责 IPX 项目，技术栈包含 Rust。"),
        "member_ipx": memory(member, "我负责 IPX 项目 的后端。"),
        "retired": memory(owner, "旧系统已经下线。"),
        "merged": memory(owner, "IPX平台旧称 需要升级。"),
        "hidden": memory(owner, "黑匣项目 的负责人是王五。"),
        "semantic": memory(owner, "团队使用这门语言编写服务。"),
    }
    db.commit()
    yield {
        "db": db, "tenant_id": tenant_id, "owner": owner, "member": member,
        "other": other, "memories": memories,
        "entities": {
            "ipx": ipx, "ipx_dup": ipx_dup, "zhang": zhang, "retired": retired,
            "merged": merged, "hidden": hidden, "rust": rust,
        },
        "headers": {"Authorization": f"Bearer {account['access_token']}"},
        "member_headers": {"Authorization": f"Bearer {issue_token(member, tenant_id)}"},
    }
    db.close()


def test_resolve_candidates_exact_alias_ambiguity_and_retired(graph):
    db, tenant_id, memories = graph["db"], graph["tenant_id"], graph["memories"]
    entities = graph["entities"]

    candidates = service.resolve_candidates(db, tenant_id, memories["owner_ipx"])
    by_entity = {item.entity_id: item for item in candidates}
    assert entities["zhang"] in by_entity
    assert by_entity[entities["zhang"]].link_type == "EXACT"
    assert by_entity[entities["zhang"]].ambiguous is False
    # 同名不同类型：两个实体都被召回并标记歧义，不自动合并。
    assert by_entity[entities["ipx"]].ambiguous is True
    assert by_entity[entities["ipx_dup"]].ambiguous is True
    assert by_entity[entities["ipx"]].link_type == "EXACT"

    alias_candidates = service.resolve_candidates(db, tenant_id, memories["merged"])
    assert alias_candidates, "alias / merged entity should resolve to the canonical entity"
    canonical = next(item for item in alias_candidates if item.entity_id == entities["ipx"])
    assert canonical.redirected_from == entities["merged"]
    assert canonical.status == "ACTIVE"

    assert service.resolve_candidates(db, tenant_id, memories["retired"]) == []


def test_mapping_lifecycle_is_idempotent_and_audited(graph):
    db, tenant_id = graph["db"], graph["tenant_id"]
    memories, entities = graph["memories"], graph["entities"]

    created = service.create_mapping(
        db, tenant_id, memories["owner_ipx"], entities["zhang"], "MANUAL",
        actor_id=graph["owner"], reason="manual link",
    )
    assert created.status == "PENDING" and created.link_type == "MANUAL"
    again = service.create_mapping(
        db, tenant_id, memories["owner_ipx"], entities["zhang"], "MANUAL",
        actor_id=graph["owner"],
    )
    assert again.id == created.id

    confirmed = service.confirm_mapping(db, tenant_id, created.id, graph["owner"], "verified")
    assert confirmed.status == "CONFIRMED"
    assert service.confirm_mapping(db, tenant_id, created.id, graph["owner"]).id == created.id

    revoked = service.revoke_mapping(db, tenant_id, created.id, graph["owner"], "wrong")
    assert revoked.status == "REVOKED"
    with pytest.raises(InvalidTransitionError):
        service.confirm_mapping(db, tenant_id, created.id, graph["owner"])

    # 撤销后允许重新建立新的待确认映射（部分唯一索引只约束有效状态）。
    recreated = service.create_mapping(
        db, tenant_id, memories["owner_ipx"], entities["zhang"], "MANUAL",
        actor_id=graph["owner"],
    )
    assert recreated.id != created.id and recreated.status == "PENDING"

    actions = {
        row["action"] for row in db.execute(
            "SELECT action FROM kg_governance_audit WHERE tenant_id=? "
            "AND target_type='memory_entity_link'", (tenant_id,),
        ).fetchall()
    }
    assert {
        "knowledge_graph.memory_link.create",
        "knowledge_graph.memory_link.confirm",
        "knowledge_graph.memory_link.revoke",
    } <= actions


def test_cross_tenant_and_unavailable_targets_are_rejected(graph):
    db, tenant_id = graph["db"], graph["tenant_id"]
    memories, entities = graph["memories"], graph["entities"]

    with pytest.raises(EntityUnavailableError):
        service.create_mapping(db, tenant_id, memories["owner_ipx"], entities["retired"], "MANUAL")
    with pytest.raises(MemoryUnavailableError):
        service.create_mapping(db, tenant_id, str(uuid.uuid4()), entities["ipx"], "MANUAL")

    other_tenant = str(uuid.uuid4())
    root = database.connect()
    root.execute("INSERT INTO tenants(id,name,slug) VALUES(?, 'Other', ?)", (other_tenant, other_tenant))
    root.execute(
        "INSERT INTO users(id,tenant_id,email,display_name,password_hash) VALUES(?,?,?,?,'h')",
        (str(uuid.uuid4()), other_tenant, f"x-{other_tenant[:8]}@example.test", "X"),
    )
    root.commit()
    other_db = database.connect(other_tenant)
    other_entity = str(uuid.uuid4())
    other_db.execute(
        "INSERT INTO entities(id,tenant_id,name,entity_type) VALUES(?,?,?,'term')",
        (other_entity, other_tenant, "外部实体"),
    )
    other_db.commit()
    try:
        with pytest.raises(EntityUnavailableError):
            service.create_mapping(db, tenant_id, memories["owner_ipx"], other_entity, "MANUAL")
        # 数据库层面同样拒绝：跨租户 memory_id 无法满足复合外键。
        with pytest.raises(Exception):
            db.execute(
                "INSERT INTO memory_entity_links(id,tenant_id,memory_id,entity_id,link_type,"
                "confidence,status,match_basis) VALUES(?,?,?,?,'MANUAL',1.0,'PENDING','manual')",
                (str(uuid.uuid4()), other_tenant, memories["owner_ipx"], entities["ipx"]),
            )
        db.rollback()
    finally:
        other_db.close()
        root.close()


def test_create_candidates_skips_ambiguous_matches(graph):
    db, tenant_id = graph["db"], graph["tenant_id"]
    memories, entities = graph["memories"], graph["entities"]

    created = service.create_candidates(
        db, tenant_id, memories["owner_ipx"], actor_id=graph["owner"],
    )
    created_entities = {link.entity_id for link in created}
    assert entities["zhang"] in created_entities
    assert entities["ipx"] not in created_entities
    assert entities["ipx_dup"] not in created_entities
    assert all(link.status == "PENDING" for link in created)


def test_semantic_matching_is_opt_in_and_capped(graph, monkeypatch):
    db, tenant_id = graph["db"], graph["tenant_id"]
    memories, entities = graph["memories"], graph["entities"]

    class StubEmbedder:
        def embed(self, texts):
            return [
                [1.0, 0.0] if text == "团队使用这门语言编写服务。" or text == "Rust" else [0.0, 1.0]
                for text in texts
            ]

    monkeypatch.setattr("services.api.embeddings.get_embedder", lambda: StubEmbedder())
    monkeypatch.setenv("IPX_MEMORY_ENTITY_SEMANTIC", "false")
    assert service.resolve_candidates(db, tenant_id, memories["semantic"]) == []

    monkeypatch.setenv("IPX_MEMORY_ENTITY_SEMANTIC", "true")
    candidates = service.resolve_candidates(db, tenant_id, memories["semantic"])
    rust = next(item for item in candidates if item.entity_id == entities["rust"])
    assert rust.link_type == "SEMANTIC"
    assert rust.confidence <= 0.85
    assert rust.ambiguous is False


def test_api_permission_matrix(graph):
    db, tenant_id = graph["db"], graph["tenant_id"]
    memories, entities = graph["memories"], graph["entities"]
    owner_headers, member_headers = graph["headers"], graph["member_headers"]

    service.create_mapping(
        db, tenant_id, memories["owner_ipx"], entities["ipx"], "MANUAL",
        actor_id=graph["owner"],
    )
    service.create_mapping(
        db, tenant_id, memories["member_ipx"], entities["ipx"], "MANUAL",
        actor_id=graph["owner"],
    )
    hidden_link = service.create_mapping(
        db, tenant_id, memories["member_ipx"], entities["hidden"], "MANUAL",
        actor_id=graph["owner"],
    )

    with TestClient(app) as client:
        # 治理接口仅管理员可用。
        assert client.get(
            "/api/knowledge-graph/memory-links", headers=member_headers,
        ).status_code == 403
        listing = client.get("/api/knowledge-graph/memory-links", headers=owner_headers)
        assert listing.status_code == 200 and listing.json()["total"] >= 3
        assert listing.json()["items"][0]["memory"]["content"]

        # 记忆侧：所有者可读自己的映射，且不可见实体被 ACL 过滤。
        own = client.get(
            f"/api/memories/{memories['member_ipx']}/entities", headers=member_headers,
        )
        assert own.status_code == 200
        visible_ids = {item["entity_id"] for item in own.json()["items"]}
        assert entities["ipx"] in visible_ids
        assert entities["hidden"] not in visible_ids
        assert client.get(
            f"/api/memories/{memories['owner_ipx']}/entities", headers=member_headers,
        ).status_code == 403

        # 实体侧：只返回调用者自己的记忆，不泄漏他人私有内容。
        entity_memories = client.get(
            f"/api/knowledge-graph/entities/{entities['ipx']}/memories",
            headers=member_headers,
        )
        assert entity_memories.status_code == 200
        memory_ids = {item["memory_id"] for item in entity_memories.json()["items"]}
        assert memory_ids == {memories["member_ipx"]}
        assert client.get(
            f"/api/knowledge-graph/entities/{entities['hidden']}/memories",
            headers=member_headers,
        ).status_code == 404

        # 候选解析：所有者或管理员；他人记忆 403。
        assert client.get(
            f"/api/knowledge-graph/memory-links/candidates?memory_id={memories['member_ipx']}",
            headers=member_headers,
        ).status_code == 200
        assert client.get(
            f"/api/knowledge-graph/memory-links/candidates?memory_id={memories['owner_ipx']}",
            headers=member_headers,
        ).status_code == 403

        # 状态迁移 API：管理员；非法迁移 422。
        assert client.post(
            f"/api/knowledge-graph/memory-links/{hidden_link.id}/confirm",
            headers=owner_headers, json={"reason": "ok"},
        ).json()["status"] == "CONFIRMED"
        assert client.post(
            f"/api/knowledge-graph/memory-links/{hidden_link.id}/confirm",
            headers=member_headers, json={},
        ).status_code == 403
        rejected = client.post(
            f"/api/knowledge-graph/memory-links/{hidden_link.id}/reject",
            headers=owner_headers, json={"reason": "late"},
        )
        assert rejected.status_code == 422
