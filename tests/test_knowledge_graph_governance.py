"""KG-03 实体治理：软合并、撤销合并与候选审批。"""
from __future__ import annotations

import uuid

import pytest

from conftest import register_account
from services.api import database, entity_governance


@pytest.fixture()
def tenant():
    account = register_account("KG Governance Tenant")
    tenant_id, user_id = account["user"]["tenant_id"], account["user"]["id"]
    db = database.connect(tenant_id)
    kb_id = str(uuid.uuid4())
    db.execute(
        "INSERT INTO knowledge_bases(id,tenant_id,name,created_by) VALUES(?,?,'KB',?)",
        (kb_id, tenant_id, user_id),
    )
    db.commit()
    yield account, db, kb_id
    db.close()


def _entity(db, tenant_id: str, name: str) -> str:
    entity_id = str(uuid.uuid4())
    db.execute(
        "INSERT INTO entities(id,tenant_id,name,entity_type) VALUES(?,?,?,'term')",
        (entity_id, tenant_id, name),
    )
    return entity_id


def _document(db, tenant_id: str, kb_id: str, user_id: str, filename: str) -> str:
    document_id = str(uuid.uuid4())
    db.execute(
        "INSERT INTO documents(id,tenant_id,knowledge_base_id,filename,media_type,content,"
        "byte_size,version,status,checksum,created_by) "
        "VALUES(?,?,?,?,'text/markdown','body',4,1,'indexed',?,?)",
        (document_id, tenant_id, kb_id, filename, uuid.uuid4().hex, user_id),
    )
    return document_id


def _headers(account: dict) -> dict:
    return {"Authorization": f"Bearer {account['access_token']}"}


def test_merge_keeps_source_and_undo_restores_every_link(tenant):
    account, db, kb_id = tenant
    tenant_id, user_id = account["user"]["tenant_id"], account["user"]["id"]

    target = _entity(db, tenant_id, "IPX 项目")
    source = _entity(db, tenant_id, "IPX 平台")
    other = _entity(db, tenant_id, "张三")
    document_id = _document(db, tenant_id, kb_id, user_id, "source.md")
    db.execute(
        "INSERT INTO document_entities(tenant_id,document_id,entity_id,weight) VALUES(?,?,?,1.0)",
        (tenant_id, document_id, source),
    )
    db.execute(
        "INSERT INTO entity_aliases(tenant_id,alias,entity_id,normalized_alias,status) "
        "VALUES(?,?,?,?,'APPROVED')",
        (tenant_id, "IPX 旧称", source, "ipx旧称"),
    )
    db.execute(
        "INSERT INTO entity_alias_evidence(tenant_id,alias,document_id) VALUES(?,?,?)",
        (tenant_id, "IPX 旧称", document_id),
    )
    fact_id = str(uuid.uuid4())
    db.execute(
        "INSERT INTO facts(id,tenant_id,subject_entity_id,predicate,object_entity_id,"
        "valid_from,confidence,extractor) VALUES(?,?,?,'RESPONSIBLE_FOR',?,now(),1.0,'rules-v1')",
        (fact_id, tenant_id, source, other),
    )
    db.execute(
        "INSERT INTO fact_evidence(tenant_id,fact_id,document_id,quote) VALUES(?,?,?,'q')",
        (tenant_id, fact_id, document_id),
    )
    relation_id = str(uuid.uuid4())
    db.execute(
        "INSERT INTO entity_relations(id,tenant_id,source_entity_id,target_entity_id,relation,"
        "document_id,weight) VALUES(?,?,?,?,?,?,1.0)",
        (relation_id, tenant_id, source, other, "RESPONSIBLE_FOR", document_id),
    )
    db.commit()

    result = entity_governance.merge_entities(
        db, tenant_id, target, source, actor_id=user_id, reason="same project",
    )
    assert result["facts_repointed"] == 1
    assert result["merge_event_id"]

    source_row = db.execute(
        "SELECT status,merged_into_id FROM entities WHERE tenant_id=? AND id=?",
        (tenant_id, source),
    ).fetchone()
    assert source_row["status"] == "MERGED"
    assert str(source_row["merged_into_id"]) == target
    assert str(db.execute(
        "SELECT subject_entity_id FROM facts WHERE id=?", (fact_id,),
    ).fetchone()["subject_entity_id"]) == target
    assert str(db.execute(
        "SELECT entity_id FROM entity_aliases WHERE alias='IPX 旧称'",
    ).fetchone()["entity_id"]) == target
    assert db.execute(
        "SELECT 1 FROM document_entities WHERE tenant_id=? AND document_id=? AND entity_id=?",
        (tenant_id, document_id, source),
    ).fetchone() is None
    assert str(db.execute(
        "SELECT source_entity_id FROM entity_relations WHERE id=?", (relation_id,),
    ).fetchone()["source_entity_id"]) == target

    undo = entity_governance.undo_merge(
        db, tenant_id, result["merge_event_id"], actor_id=user_id, reason="mistake",
    )
    assert undo["relations_restored"] == 1

    restored = db.execute(
        "SELECT status,merged_into_id FROM entities WHERE tenant_id=? AND id=?",
        (tenant_id, source),
    ).fetchone()
    assert restored["status"] == "ACTIVE"
    assert restored["merged_into_id"] is None
    assert str(db.execute(
        "SELECT subject_entity_id FROM facts WHERE id=?", (fact_id,),
    ).fetchone()["subject_entity_id"]) == source
    assert str(db.execute(
        "SELECT entity_id FROM entity_aliases WHERE alias='IPX 旧称'",
    ).fetchone()["entity_id"]) == source
    assert db.execute(
        "SELECT 1 FROM document_entities WHERE tenant_id=? AND document_id=? AND entity_id=?",
        (tenant_id, document_id, source),
    ).fetchone() is not None
    assert str(db.execute(
        "SELECT source_entity_id FROM entity_relations WHERE id=?", (relation_id,),
    ).fetchone()["source_entity_id"]) == source
    # 合并时自动登记的 source 名称别名在撤销后移除。
    assert db.execute(
        "SELECT 1 FROM entity_aliases WHERE tenant_id=? AND alias='IPX 平台'",
        (tenant_id,),
    ).fetchone() is None


def test_merge_candidate_approve_reject_and_undo_via_api(tenant):
    from fastapi.testclient import TestClient

    from services.api.main import app

    account, db, kb_id = tenant
    tenant_id = account["user"]["tenant_id"]
    short = _entity(db, tenant_id, "星云平台")
    long = _entity(db, tenant_id, "星云平台升级项目")
    second_short = _entity(db, tenant_id, "银河计划")
    second_long = _entity(db, tenant_id, "银河计划二期")
    db.commit()
    headers = _headers(account)

    with TestClient(app) as client:
        refreshed = client.post(
            "/api/knowledge-graph/governance/merge-candidates/refresh",
            headers=headers, json={"limit": 50},
        )
        assert refreshed.status_code == 200, refreshed.text
        pairs = {
            (item["source_entity_id"], item["target_entity_id"])
            for item in refreshed.json()["candidates"]
        }
        assert (short, long) in pairs
        assert (second_short, second_long) in pairs

        pending = client.get(
            "/api/knowledge-graph/governance/merge-candidates", headers=headers,
        ).json()["candidates"]
        candidate = next(
            item for item in pending
            if item["source_entity_id"] == short and item["target_entity_id"] == long
        )

        approved = client.post(
            f"/api/knowledge-graph/governance/merge-candidates/{candidate['id']}/approve",
            headers=headers, json={"reason": "same product"},
        )
        assert approved.status_code == 200, approved.text
        assert approved.json()["status"] == "APPROVED"
        assert approved.json()["merge_event_id"]

        events = client.get(
            "/api/knowledge-graph/governance/merges", headers=headers,
        ).json()["events"]
        merge_event = next(item for item in events if item["id"] == approved.json()["merge_event_id"])
        assert merge_event["action"] == "MERGE"

        undone = client.post(
            f"/api/knowledge-graph/governance/merges/{merge_event['id']}/undo",
            headers=headers, json={"reason": "revert"},
        )
        assert undone.status_code == 200, undone.text

        # 撤销后再次批准会因候选已决策而冲突。
        again = client.post(
            f"/api/knowledge-graph/governance/merge-candidates/{candidate['id']}/approve",
            headers=headers, json={},
        )
        assert again.status_code == 409

        remaining = client.get(
            "/api/knowledge-graph/governance/merge-candidates", headers=headers,
        ).json()["candidates"]
        reject_target = next(
            item for item in remaining
            if item["source_entity_id"] == second_short
        )
        rejected = client.post(
            f"/api/knowledge-graph/governance/merge-candidates/{reject_target['id']}/reject",
            headers=headers, json={"reason": "different initiative"},
        )
        assert rejected.status_code == 200, rejected.text
        assert rejected.json()["status"] == "REJECTED"


def test_governance_endpoints_require_admin(tenant):
    from fastapi.testclient import TestClient

    from conftest import issue_token
    from services.api.main import app

    account, db, _ = tenant
    tenant_id = account["user"]["tenant_id"]
    member_id = str(uuid.uuid4())
    db.execute(
        "INSERT INTO users(id,tenant_id,email,display_name,password_hash) "
        "VALUES(?,?,?,'Member','h')",
        (member_id, tenant_id, f"member-{member_id[:8]}@example.test"),
    )
    db.commit()
    member = {"Authorization": f"Bearer {issue_token(member_id, tenant_id)}"}

    with TestClient(app) as client:
        assert client.get(
            "/api/knowledge-graph/governance/merge-candidates", headers=member,
        ).status_code == 403
        assert client.post(
            "/api/knowledge-graph/governance/merges", headers=member,
            json={"target_entity_id": str(uuid.uuid4()), "source_entity_id": str(uuid.uuid4())},
        ).status_code == 403


def test_alias_management_api_adds_lists_and_removes(tenant):
    from fastapi.testclient import TestClient

    from services.api.main import app

    account, db, kb_id = tenant
    tenant_id, user_id = account["user"]["tenant_id"], account["user"]["id"]
    entity_id = _entity(db, tenant_id, "IPX 项目")
    document_id = _document(db, tenant_id, kb_id, user_id, "alias.md")
    db.commit()
    headers = _headers(account)

    with TestClient(app) as client:
        created = client.post(
            f"/api/knowledge-graph/entities/{entity_id}/aliases",
            headers=headers,
            json={"alias": "IPX 旧称", "source_document_id": document_id, "reason": "manual"},
        )
        assert created.status_code == 201, created.text

        listed = client.get(
            f"/api/knowledge-graph/entities/{entity_id}/aliases", headers=headers,
        ).json()["aliases"]
        assert len(listed) == 1
        assert listed[0]["alias"] == "IPX 旧称"
        assert [item["filename"] for item in listed[0]["documents"]] == ["alias.md"]

        removed = client.delete(
            f"/api/knowledge-graph/entities/{entity_id}/aliases",
            headers=headers,
            params={"alias": "IPX 旧称"},
        )
        assert removed.status_code == 200, removed.text
        assert client.get(
            f"/api/knowledge-graph/entities/{entity_id}/aliases", headers=headers,
        ).json()["aliases"] == []

    actions = {
        row["action"] for row in db.execute(
            "SELECT action FROM kg_governance_audit WHERE tenant_id=?", (tenant_id,),
        ).fetchall()
    }
    assert {"knowledge_graph.entity.alias.add", "knowledge_graph.entity.alias.remove"} <= actions


def test_relationship_evidence_review_recomputes_relation_status(tenant):
    from fastapi.testclient import TestClient

    from services.api.entity_resolution import link_fact_relations
    from services.api.main import app

    account, db, kb_id = tenant
    tenant_id, user_id = account["user"]["tenant_id"], account["user"]["id"]
    source = _entity(db, tenant_id, "张三")
    target = _entity(db, tenant_id, "IPX 项目")
    document_id = _document(db, tenant_id, kb_id, user_id, "review.md")
    link_fact_relations(
        db, tenant_id, subject_id=source, predicate="RESPONSIBLE_FOR",
        object_id=target, document_id=document_id, excerpt="张三负责 IPX 项目",
    )
    db.commit()
    relation = db.execute(
        "SELECT id FROM entity_relations WHERE tenant_id=? AND source_entity_id=? "
        "AND target_entity_id=?", (tenant_id, source, target),
    ).fetchone()
    relationship_id = str(relation["id"])
    evidence_id = str(db.execute(
        "SELECT id FROM entity_relation_evidence WHERE tenant_id=? AND relation_id=?",
        (tenant_id, relationship_id),
    ).fetchone()["id"])
    headers = _headers(account)

    with TestClient(app) as client:
        retracted = client.post(
            f"/api/knowledge-graph/relationships/{relationship_id}/review",
            headers=headers,
            json={"evidence_id": evidence_id, "action": "retract", "reason": "wrong source"},
        )
        assert retracted.status_code == 200, retracted.text
        assert retracted.json()["evidence_status"] == "RETRACTED"
        assert retracted.json()["relationship_status"] == "RETRACTED"

        restored = client.post(
            f"/api/knowledge-graph/relationships/{relationship_id}/review",
            headers=headers,
            json={"evidence_id": evidence_id, "action": "approve", "reason": "verified"},
        )
        assert restored.json()["relationship_status"] == "ACTIVE"

    audit = db.execute(
        "SELECT COUNT(*) AS count FROM kg_governance_audit WHERE tenant_id=? "
        "AND action='knowledge_graph.relationship.evidence.review'",
        (tenant_id,),
    ).fetchone()
    assert int(audit["count"]) == 2
