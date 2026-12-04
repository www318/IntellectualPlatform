"""KG-06 图谱 ACL：节点、关系、证据逐级过滤与权限重算。"""
from __future__ import annotations

import json
import uuid

import pytest

from services.api import database, graph_acl
from services.api.context_facts import extract_and_store
from services.api.document_acl import replace_document_acl
from services.knowledge_graph import worker
from services.outbox_relay import relay

PUBLIC_CONTENT = "张三负责 IPX 项目，自 2025 年 1 月起。"
SECRET_CONTENT = "张三负责 IPX 项目，自 2025 年 6 月起。王五负责 黑匣项目，自 2025 年 7 月起。"


@pytest.fixture()
def graph():
    from packages.connector_hub.models import AclEntry

    from conftest import register_account

    account = register_account("KG ACL Tenant")
    tenant_id = account["user"]["tenant_id"]
    owner = account["user"]["id"]
    other = str(uuid.uuid4())
    db = database.connect(tenant_id)
    db.execute(
        "INSERT INTO users(id,tenant_id,email,display_name,password_hash) "
        "VALUES(?,?,'other@example.test','Other','h')",
        (other, tenant_id),
    )
    kb_id = str(uuid.uuid4())
    db.execute(
        "INSERT INTO knowledge_bases(id,tenant_id,name,created_by) VALUES(?,?,'KB',?)",
        (kb_id, tenant_id, owner),
    )
    db.commit()

    def document(content: str, filename: str) -> str:
        document_id = str(uuid.uuid4())
        db.execute(
            "INSERT INTO documents(id,tenant_id,knowledge_base_id,filename,media_type,content,byte_size,"
            "version,status,checksum,created_by) "
            "VALUES(?,?,?,?,'text/markdown',?,?,1,'indexed',?,?)",
            (document_id, tenant_id, kb_id, filename, content, len(content.encode()),
             uuid.uuid4().hex, owner),
        )
        db.commit()
        extract_and_store(db, tenant_id, document_id, content)
        return document_id

    public = document(PUBLIC_CONTENT, "public.md")
    secret = document(SECRET_CONTENT, "secret.md")
    replace_document_acl(db, tenant_id, secret, [AclEntry("user", other)])

    def relation_id(source: str, target: str) -> str:
        row = db.execute(
            "SELECT r.id FROM entity_relations r "
            "JOIN entities s ON s.id=r.source_entity_id AND s.tenant_id=r.tenant_id "
            "JOIN entities o ON o.id=r.target_entity_id AND o.tenant_id=r.tenant_id "
            "WHERE r.tenant_id=? AND s.name=? AND o.name=?",
            (tenant_id, source, target),
        ).fetchone()
        return str(row["id"])

    def entity_id(name: str) -> str:
        row = db.execute(
            "SELECT id FROM entities WHERE tenant_id=? AND name=?", (tenant_id, name),
        ).fetchone()
        return str(row["id"])

    yield {
        "account": account, "db": db, "tenant_id": tenant_id, "owner": owner,
        "other": other, "kb_id": kb_id, "public": public, "secret": secret,
        "relation_id": relation_id, "entity_id": entity_id,
    }
    db.close()


def test_relation_visible_when_any_source_is_visible(graph):
    tenant_id, owner = graph["tenant_id"], graph["owner"]
    db, relation_id = graph["db"], graph["relation_id"]
    rel = relation_id("张三", "IPX 项目")

    assert graph_acl.can_read_relationship(db, tenant_id, owner, rel)
    assert rel in graph_acl.filter_visible_edges(db, tenant_id, owner, None)
    # 只有机密文档支撑的关系对普通用户不可见。
    assert not graph_acl.can_read_relationship(
        db, tenant_id, owner, relation_id("王五", "黑匣项目"),
    )


def test_evidence_is_filtered_to_visible_documents(graph):
    tenant_id, owner = graph["tenant_id"], graph["owner"]
    db, public = graph["db"], graph["public"]
    rel = graph["relation_id"]("张三", "IPX 项目")

    rows = db.execute(
        "SELECT id,relation_id,document_id,excerpt FROM entity_relation_evidence "
        "WHERE tenant_id=? AND relation_id=?",
        (tenant_id, rel),
    ).fetchall()
    assert len(rows) == 2
    visible = graph_acl.visible_evidence(db, tenant_id, owner, rows)
    assert [str(item["document_id"]) for item in visible] == [public]
    assert all("黑匣" not in item["excerpt"] for item in visible)


def test_entity_and_alias_acl_follows_sources(graph):
    tenant_id, owner, other = graph["tenant_id"], graph["owner"], graph["other"]
    db = graph["db"]

    zhang = graph["entity_id"]("张三")
    wang = graph["entity_id"]("王五")
    assert graph_acl.can_read_entity(db, tenant_id, owner, zhang)
    assert not graph_acl.can_read_entity(db, tenant_id, owner, wang)
    assert graph_acl.can_read_entity(db, tenant_id, other, wang)

    permissions = graph_acl.get_effective_permissions(db, tenant_id, owner, zhang)
    assert permissions["can_read"] is True
    assert [item["document_id"] for item in permissions["visible_sources"]] == [graph["public"]]
    assert graph_acl.get_effective_permissions(db, tenant_id, owner, wang)["can_read"] is False


def test_admin_sees_whole_tenant_but_acl_revocation_is_immediate(graph):
    from packages.connector_hub.models import AclEntry

    tenant_id, owner = graph["tenant_id"], graph["owner"]
    db = graph["db"]
    rel = graph["relation_id"]("张三", "IPX 项目")

    assert graph_acl.can_read_relationship(db, tenant_id, owner, rel, admin=True)
    assert rel in graph_acl.filter_visible_edges(db, tenant_id, owner, None, admin=True)

    # 撤销公开文档对 owner 的可见性后，关系立即变为不可见。
    replace_document_acl(db, tenant_id, graph["public"], [AclEntry("user", graph["other"])])
    assert not graph_acl.can_read_relationship(db, tenant_id, owner, rel)
    assert graph_acl.filter_visible_edges(db, tenant_id, owner, None) == set()


def test_recalculate_retracts_orphaned_relations_and_audits(graph):
    tenant_id, owner = graph["tenant_id"], graph["owner"]
    db = graph["db"]
    rel = graph["relation_id"]("王五", "黑匣项目")
    db.execute(
        "UPDATE entity_relation_evidence SET status='RETRACTED' "
        "WHERE tenant_id=? AND relation_id=?",
        (tenant_id, rel),
    )
    db.commit()

    result = graph_acl.recalculate_visibility(
        db, tenant_id, actor_id=owner, reason="source revoked",
    )

    assert result["retracted"] == 1
    status = db.execute("SELECT status FROM entity_relations WHERE id=?", (rel,)).fetchone()["status"]
    assert status == "RETRACTED"
    audit = db.execute(
        "SELECT action,reason FROM kg_governance_audit WHERE tenant_id=? "
        "AND action='knowledge_graph.acl.recalculate'",
        (tenant_id,),
    ).fetchone()
    assert audit is not None and audit["reason"] == "source revoked"


def test_acl_recalculation_via_outbox_worker(graph):
    tenant_id = graph["tenant_id"]
    db = graph["db"]

    assert graph_acl.enqueue_recalculation(db, tenant_id, reason="manual")
    db.commit()
    row = db.execute(
        "SELECT event_type,payload FROM outbox_events WHERE tenant_id=?", (tenant_id,),
    ).fetchone()
    assert row["event_type"] == graph_acl.ACL_RECALC_EVENT_TYPE
    assert relay.resolve_queue(row["event_type"]) == "ipx.knowledge_graph.jobs"
    payload = row["payload"]
    payload = json.loads(payload) if isinstance(payload, str) else payload
    assert payload["tenant_id"] == tenant_id

    event = {
        "type": graph_acl.ACL_RECALC_EVENT_TYPE,
        "tenant_id": tenant_id,
        "data": {"tenant_id": tenant_id, "reason": "manual"},
    }
    assert worker.handle_event(event) == "recalculated"
