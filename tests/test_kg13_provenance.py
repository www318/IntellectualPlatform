"""KG-13-03 Provenance：来源登记、幂等、历史、撤销与访问校验。"""
from __future__ import annotations

import hashlib
import uuid

import pytest
from fastapi.testclient import TestClient

from conftest import issue_token, register_account
from services.api import database
from services.api.document_acl import replace_document_acl
from services.api.main import app
from services.knowledge_graph.memory_integration.errors import (
    ProvenanceError,
    SourceNotFoundError,
)
from services.knowledge_graph.memory_integration.provenance import MemoryProvenanceService

service = MemoryProvenanceService()


@pytest.fixture()
def graph():
    from packages.connector_hub.models import AclEntry

    account = register_account("KG13 Provenance")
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

    def conversation(user_id: str, title: str) -> str:
        conversation_id = str(uuid.uuid4())
        db.execute(
            "INSERT INTO agent_conversations(id,tenant_id,user_id,knowledge_base_id,title) "
            "VALUES(?,?,?,?,?)",
            (conversation_id, tenant_id, user_id, kb_id, title),
        )
        return conversation_id

    def run(user_id: str, question: str) -> str:
        run_id = str(uuid.uuid4())
        db.execute(
            "INSERT INTO agent_runs(id,tenant_id,user_id,knowledge_base_id,question,status) "
            "VALUES(?,?,?,?,?,'completed')",
            (run_id, tenant_id, user_id, kb_id, question),
        )
        return run_id

    def memory(user_id: str, content: str) -> str:
        memory_id = str(uuid.uuid4())
        db.execute(
            "INSERT INTO agent_memories(id,tenant_id,user_id,kind,content,content_hash,"
            "confidence,source,status) VALUES(?,?,?,'project',?,?,0.8,'explicit','active')",
            (
                memory_id, tenant_id, user_id, content,
                hashlib.sha256(content.encode()).hexdigest(),
            ),
        )
        return memory_id

    public = document("public.md", "张三负责 IPX 项目。")
    secret = document("secret.md", "黑匣项目的负责人是王五。")

    entity_id = str(uuid.uuid4())
    db.execute(
        "INSERT INTO entities(id,tenant_id,name,entity_type) VALUES(?,?,?,'term')",
        (entity_id, tenant_id, "IPX 项目"),
    )
    db.execute(
        "INSERT INTO document_entities(tenant_id,document_id,entity_id,weight) VALUES(?,?,?,1.0)",
        (tenant_id, public, entity_id),
    )
    relation_id = str(uuid.uuid4())
    db.execute(
        "INSERT INTO entity_relations(id,tenant_id,source_entity_id,target_entity_id,"
        "relation,document_id,weight,confidence,status) VALUES(?,?,?,?,'RESPONSIBLE_FOR',?,1.0,0.9,'ACTIVE')",
        (relation_id, tenant_id, entity_id, entity_id, public),
    )
    public_evidence = str(uuid.uuid4())
    db.execute(
        "INSERT INTO entity_relation_evidence(id,tenant_id,relation_id,document_id,excerpt) "
        "VALUES(?,?,?,?,'张三负责 IPX 项目')",
        (public_evidence, tenant_id, relation_id, public),
    )
    secret_relation = str(uuid.uuid4())
    db.execute(
        "INSERT INTO entity_relations(id,tenant_id,source_entity_id,target_entity_id,"
        "relation,document_id,weight,confidence,status) VALUES(?,?,?,?,'RELATED_TO',?,1.0,0.9,'ACTIVE')",
        (secret_relation, tenant_id, entity_id, entity_id, secret),
    )
    hidden_evidence = str(uuid.uuid4())
    db.execute(
        "INSERT INTO entity_relation_evidence(id,tenant_id,relation_id,document_id,excerpt) "
        "VALUES(?,?,?,?,'黑匣项目负责人')",
        (hidden_evidence, tenant_id, secret_relation, secret),
    )
    replace_document_acl(db, tenant_id, secret, [AclEntry("user", other)])

    memories = {
        "owner": memory(owner, "IPX 项目的知识图谱由团队 A 负责维护。"),
        "member": memory(member, "我负责 IPX 项目的后端。"),
    }
    db.commit()
    yield {
        "db": db, "tenant_id": tenant_id, "owner": owner, "member": member,
        "other": other, "kb_id": kb_id, "memories": memories,
        "documents": {"public": public, "secret": secret},
        "conversations": {
            "owner": conversation(owner, "owner chat"),
            "member": conversation(member, "member chat"),
        },
        "runs": {"owner": run(owner, "IPX 谁负责？")},
        "evidence": {"public": public_evidence, "hidden": hidden_evidence},
        "entity_id": entity_id,
        "headers": {"Authorization": f"Bearer {account['access_token']}"},
        "member_headers": {"Authorization": f"Bearer {issue_token(member, tenant_id)}"},
    }
    db.close()


def test_create_provenance_for_conversation_run_and_document(graph):
    db, tenant_id = graph["db"], graph["tenant_id"]
    memory_id = graph["memories"]["owner"]

    conversation = service.create_provenance(
        db, tenant_id, memory_id, "CONVERSATION", graph["conversations"]["owner"],
        actor_id=graph["owner"], extraction_method="llm", excerpt="团队 A 负责维护",
    )
    run = service.create_provenance(
        db, tenant_id, memory_id, "RUN", graph["runs"]["owner"], actor_id=graph["owner"],
    )
    document = service.create_provenance(
        db, tenant_id, memory_id, "DOCUMENT", graph["documents"]["public"],
        actor_id=graph["owner"], source_version=1,
    )

    assert {conversation.source_type, run.source_type, document.source_type} == {
        "CONVERSATION", "RUN", "DOCUMENT",
    }
    assert all(item.status == "ACTIVE" for item in (conversation, run, document))
    assert document.source_version == 1
    sources = service.get_memory_sources(
        db, tenant_id, memory_id, user_id=graph["owner"],
    )
    assert sources["total"] == 3
    assert all(item["valid"] for item in sources["items"])


def test_forged_and_cross_tenant_sources_are_rejected(graph):
    db, tenant_id = graph["db"], graph["tenant_id"]
    memory_id = graph["memories"]["owner"]

    with pytest.raises(SourceNotFoundError):
        service.create_provenance(
            db, tenant_id, memory_id, "CONVERSATION", str(uuid.uuid4()),
        )
    with pytest.raises(ProvenanceError):
        service.create_provenance(db, tenant_id, memory_id, "DOCUMENT", "not-a-uuid")

    other_tenant = str(uuid.uuid4())
    root = database.connect()
    root.execute("INSERT INTO tenants(id,name,slug) VALUES(?, 'Other', ?)", (other_tenant, other_tenant))
    root.commit()
    other_db = database.connect(other_tenant)
    other_user = str(uuid.uuid4())
    other_kb = str(uuid.uuid4())
    other_conversation = str(uuid.uuid4())
    try:
        other_db.execute(
            "INSERT INTO users(id,tenant_id,email,display_name,password_hash) VALUES(?,?,?,?,'h')",
            (other_user, other_tenant, f"o-{other_user[:8]}@example.test", "O"),
        )
        other_db.execute(
            "INSERT INTO knowledge_bases(id,tenant_id,name,created_by) VALUES(?,?,'KB',?)",
            (other_kb, other_tenant, other_user),
        )
        other_db.execute(
            "INSERT INTO agent_conversations(id,tenant_id,user_id,knowledge_base_id,title) "
            "VALUES(?,?,?,?,'foreign')",
            (other_conversation, other_tenant, other_user, other_kb),
        )
        other_db.commit()
        with pytest.raises(SourceNotFoundError):
            service.create_provenance(
                db, tenant_id, memory_id, "CONVERSATION", other_conversation,
            )
    finally:
        other_db.close()
        root.close()


def test_duplicate_create_is_idempotent_and_version_update_keeps_history(graph):
    db, tenant_id = graph["db"], graph["tenant_id"]
    memory_id = graph["memories"]["owner"]
    document_id = graph["documents"]["public"]

    first = service.create_provenance(
        db, tenant_id, memory_id, "DOCUMENT", document_id, source_version=1,
    )
    again = service.create_provenance(
        db, tenant_id, memory_id, "DOCUMENT", document_id, source_version=1,
    )
    assert again.id == first.id

    second = service.create_provenance(
        db, tenant_id, memory_id, "DOCUMENT", document_id, source_version=2,
    )
    assert second.id != first.id and second.source_version == 2

    rows = {
        item["id"]: item for item in service.get_memory_sources(
            db, tenant_id, memory_id, user_id=graph["owner"],
        )["items"]
    }
    assert rows[first.id]["status"] == "SUPERSEDED"
    assert rows[first.id]["superseded_by"] == second.id
    assert rows[first.id]["valid"] is False
    assert rows[second.id]["status"] == "ACTIVE" and rows[second.id]["valid"] is True


def test_revoked_and_deleted_sources_become_invalid(graph):
    db, tenant_id = graph["db"], graph["tenant_id"]
    memory_id = graph["memories"]["owner"]

    revoked = service.create_provenance(
        db, tenant_id, memory_id, "RUN", graph["runs"]["owner"],
    )
    assert service.revoke_provenance(db, tenant_id, revoked.id, graph["owner"]).status == "REVOKED"
    assert service.revoke_provenance(db, tenant_id, revoked.id, graph["owner"]).status == "REVOKED"

    conversation_id = graph["conversations"]["owner"]
    service.create_provenance(db, tenant_id, memory_id, "CONVERSATION", conversation_id)
    db.execute("DELETE FROM agent_conversations WHERE tenant_id=? AND id=?", (tenant_id, conversation_id))
    db.commit()

    items = {
        item["source_type"]: item for item in service.get_memory_sources(
            db, tenant_id, memory_id, user_id=graph["owner"],
        )["items"]
    }
    assert items["RUN"]["status"] == "REVOKED" and items["RUN"]["valid"] is False
    assert items["CONVERSATION"]["source_exists"] is False
    assert items["CONVERSATION"]["valid"] is False


def test_graph_evidence_access_follows_document_acl(graph):
    db, tenant_id = graph["db"], graph["tenant_id"]
    memory_id = graph["memories"]["member"]

    service.create_provenance(
        db, tenant_id, memory_id, "GRAPH_EVIDENCE", graph["evidence"]["public"],
    )
    service.create_provenance(
        db, tenant_id, memory_id, "GRAPH_EVIDENCE", graph["evidence"]["hidden"],
    )
    items = {
        item["source_id"]: item for item in service.get_memory_sources(
            db, tenant_id, memory_id, user_id=graph["member"],
        )["items"]
    }
    assert items[graph["evidence"]["public"]]["accessible"] is True
    assert items[graph["evidence"]["hidden"]]["accessible"] is False
    assert items[graph["evidence"]["hidden"]]["excerpt"] == ""

    access = service.verify_source_access(
        db, tenant_id, "GRAPH_EVIDENCE", graph["evidence"]["hidden"], user_id=graph["other"],
    )
    assert access["exists"] is True and access["accessible"] is True


def test_api_provenance_permissions_and_redaction(graph):
    db, tenant_id = graph["db"], graph["tenant_id"]
    memories = graph["memories"]
    owner_headers, member_headers = graph["headers"], graph["member_headers"]

    service.create_provenance(
        db, tenant_id, memories["owner"], "DOCUMENT", graph["documents"]["public"],
        excerpt="公开摘录",
    )
    service.create_provenance(
        db, tenant_id, memories["owner"], "DOCUMENT", graph["documents"]["secret"],
        excerpt="机密摘录",
    )
    service.create_provenance(
        db, tenant_id, memories["owner"], "CONVERSATION", graph["conversations"]["owner"],
        excerpt="对话摘录",
    )
    service.create_provenance(
        db, tenant_id, memories["member"], "CONVERSATION", graph["conversations"]["member"],
        excerpt="成员对话摘录",
    )
    service.create_provenance(
        db, tenant_id, memories["member"], "DOCUMENT", graph["documents"]["secret"],
        excerpt="机密摘录",
    )
    # 实体映射：用于实体侧来源查询。
    from services.knowledge_graph.memory_integration.mapping_service import (
        MemoryEntityMappingService,
    )

    mapping = MemoryEntityMappingService()
    mapping.create_mapping(
        db, tenant_id, memories["owner"], graph["entity_id"], "MANUAL", actor_id=graph["owner"],
    )
    mapping.create_mapping(
        db, tenant_id, memories["member"], graph["entity_id"], "MANUAL", actor_id=graph["owner"],
    )

    with TestClient(app) as client:
        assert client.post(
            "/api/knowledge-graph/memory-provenance",
            headers=member_headers,
            json={"memory_id": memories["member"], "source_type": "RUN",
                  "source_id": graph["runs"]["owner"]},
        ).status_code == 403

        own = client.get(
            f"/api/memories/{memories['owner']}/provenance", headers=owner_headers,
        )
        assert own.status_code == 200, own.text
        public_item = next(
            item for item in own.json()["items"]
            if item["source_id"] == graph["documents"]["public"]
        )
        secret_item = next(
            item for item in own.json()["items"]
            if item["source_id"] == graph["documents"]["secret"]
        )
        conversation_item = next(
            item for item in own.json()["items"] if item["source_type"] == "CONVERSATION"
        )
        # 管理员在本租户内可读文档（与既有 Document ACL 语义一致），摘录可见。
        assert public_item["accessible"] is True and public_item["excerpt"] == "公开摘录"
        assert secret_item["accessible"] is True
        # Conversation 属于用户私有数据：仅所有者可访问，管理员也不例外。
        assert conversation_item["accessible"] is True

        assert client.get(
            f"/api/memories/{memories['owner']}/provenance", headers=member_headers,
        ).status_code == 403

        member_view = client.get(
            f"/api/memories/{memories['member']}/provenance", headers=member_headers,
        )
        assert member_view.status_code == 200
        member_items = {item["source_type"]: item for item in member_view.json()["items"]}
        assert member_items["CONVERSATION"]["accessible"] is True
        assert member_items["DOCUMENT"]["accessible"] is False
        assert member_items["DOCUMENT"]["excerpt"] == ""

        # 管理员读取他人记忆的来源：Conversation 仍不可访问，摘录被隐藏。
        admin_view = client.get(
            f"/api/memories/{memories['member']}/provenance", headers=owner_headers,
        ).json()["items"]
        admin_conversation = next(
            item for item in admin_view if item["source_type"] == "CONVERSATION"
        )
        assert admin_conversation["accessible"] is False and admin_conversation["excerpt"] == ""

        entity_view = client.get(
            f"/api/knowledge-graph/entities/{graph['entity_id']}/provenance",
            headers=member_headers,
        )
        assert entity_view.status_code == 200
        assert {item["memory_id"] for item in entity_view.json()["items"]} == {memories["member"]}
