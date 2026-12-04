"""IPX Context Engine Phase 1：候选审批、冲突裁决与双时态记忆生命周期。"""
from __future__ import annotations

import uuid
from datetime import UTC, datetime

import pytest

from services.api import database, memory_governance


@pytest.fixture()
def tenant():
    from conftest import register_account

    account = register_account("Governance Tenant")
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


def _document(db, tenant_id: str, kb_id: str, user_id: str, content: str, filename: str) -> str:
    document_id = str(uuid.uuid4())
    db.execute(
        "INSERT INTO documents(id,tenant_id,knowledge_base_id,filename,media_type,content,byte_size,"
        "version,status,checksum,created_by) "
        "VALUES(?,?,?,?,'text/markdown',?,?,1,'indexed',?,?)",
        (document_id, tenant_id, kb_id, filename, content, len(content.encode()), uuid.uuid4().hex, user_id),
    )
    db.commit()
    return document_id


def test_fact_candidate_approve_promotes_with_deterministic_id(tenant):
    from services.api.context_facts import _NAMESPACE, list_facts

    account, db, kb_id = tenant
    tenant_id, user_id = account["user"]["tenant_id"], account["user"]["id"]
    content = "张三负责 IPX 项目，自 2025 年 1 月起。"
    document_id = _document(db, tenant_id, kb_id, user_id, content, "a.md")
    valid_from = datetime(2025, 1, 1, tzinfo=UTC)

    candidate_id = memory_governance.propose_fact_candidate(
        db, tenant_id,
        subject="张三", predicate="RESPONSIBLE_FOR", object_value="IPX 项目",
        valid_from=valid_from, confidence=0.7,
        extractor="rules-v1", source_document_id=document_id, quote=content,
    )
    db.commit()
    assert candidate_id
    pending = memory_governance.list_fact_candidates(db, tenant_id)
    assert len(pending) == 1 and pending[0]["status"] == "pending"

    decided = memory_governance.decide_fact_candidate(
        db, tenant_id, candidate_id, approve=True, decided_by=user_id,
    )
    assert decided["status"] == "approved"
    expected_id = str(uuid.uuid5(
        _NAMESPACE,
        f"{tenant_id}|张三|RESPONSIBLE_FOR|IPX 项目|2025-01-01",
    ))
    assert decided["promoted_fact_id"] == expected_id

    facts = list_facts(db, tenant_id, user_id)
    assert len(facts) == 1 and facts[0]["subject"] == "张三"
    assert facts[0]["evidence"][0]["quote"] == content
    row = db.execute(
        "SELECT status FROM facts WHERE id=?", (expected_id,),
    ).fetchone()
    assert str(row["status"]) == "active"


def test_fact_candidate_propose_is_idempotent_and_reject_keeps_fact_out(tenant):
    account, db, kb_id = tenant
    tenant_id, user_id = account["user"]["tenant_id"], account["user"]["id"]
    kwargs = dict(
        subject="李四", predicate="RESPONSIBLE_FOR", object_value="采购",
        valid_from=datetime(2025, 2, 1, tzinfo=UTC),
    )
    first = memory_governance.propose_fact_candidate(db, tenant_id, **kwargs)
    duplicate = memory_governance.propose_fact_candidate(db, tenant_id, **kwargs)
    db.commit()
    assert first and duplicate is None
    count = db.execute("SELECT count(*) AS c FROM fact_candidates").fetchone()["c"]
    assert count == 1

    decided = memory_governance.decide_fact_candidate(
        db, tenant_id, first, approve=False, decided_by=user_id, note="误抽",
    )
    assert decided["status"] == "rejected" and decided["promoted_fact_id"] is None
    facts = db.execute("SELECT count(*) AS c FROM facts").fetchone()["c"]
    assert facts == 0
    with pytest.raises(ValueError):
        memory_governance.decide_fact_candidate(db, tenant_id, first, approve=True)


def test_conflict_detection_and_resolution_keep_a(tenant):
    from services.api.context_facts import extract_and_store

    account, db, kb_id = tenant
    tenant_id, user_id = account["user"]["tenant_id"], account["user"]["id"]
    for content, filename in (
        ("张三担任技术总监，自 2025 年 1 月起。", "a.md"),
        ("张三担任产品总监，自 2025 年 1 月起。", "b.md"),
    ):
        document_id = _document(db, tenant_id, kb_id, user_id, content, filename)
        extract_and_store(db, tenant_id, document_id, content)

    opened = memory_governance.detect_fact_conflicts(db, tenant_id)
    assert opened == 1
    # 幂等：重复检测不重复登记
    assert memory_governance.detect_fact_conflicts(db, tenant_id) == 0

    conflicts = memory_governance.list_fact_conflicts(db, tenant_id)
    assert len(conflicts) == 1
    conflict = conflicts[0]
    assert conflict["status"] == "open"
    assert conflict["conflict_key"].startswith("HOLDS_POSITION:")
    assert {conflict["object_a"], conflict["object_b"]} == {"技术总监", "产品总监"}

    resolved = memory_governance.resolve_fact_conflict(
        db, tenant_id, conflict["id"], resolution="keep_a", resolved_by=user_id,
    )
    assert resolved["status"] == "resolved" and resolved["resolution"] == "keep_a"
    loser = db.execute(
        "SELECT status,valid_to,tx_to FROM facts WHERE id=?", (conflict["fact_b_id"],),
    ).fetchone()
    winner = db.execute(
        "SELECT status,tx_to FROM facts WHERE id=?", (conflict["fact_a_id"],),
    ).fetchone()
    assert str(loser["status"]) == "superseded" and loser["tx_to"] is not None
    assert str(winner["status"]) == "active" and winner["tx_to"] is None
    with pytest.raises(ValueError):
        memory_governance.resolve_fact_conflict(db, tenant_id, conflict["id"], resolution="keep_b")


def test_conflict_dispute_then_keep_both_restores_active(tenant):
    from services.api.context_facts import extract_and_store, list_facts

    account, db, kb_id = tenant
    tenant_id, user_id = account["user"]["tenant_id"], account["user"]["id"]
    for content, filename in (
        ("张三担任技术总监，自 2025 年 1 月起。", "a.md"),
        ("张三担任产品总监，自 2025 年 1 月起。", "b.md"),
    ):
        document_id = _document(db, tenant_id, kb_id, user_id, content, filename)
        extract_and_store(db, tenant_id, document_id, content)
    memory_governance.detect_fact_conflicts(db, tenant_id)
    conflict = memory_governance.list_fact_conflicts(db, tenant_id)[0]

    memory_governance.mark_conflict_disputed(db, tenant_id, conflict["id"])
    statuses = {
        str(row["status"])
        for row in db.execute("SELECT status FROM facts").fetchall()
    }
    assert statuses == {"disputed"}
    # 争议中的事实暂停注入
    assert list_facts(db, tenant_id, user_id) == []

    resolved = memory_governance.resolve_fact_conflict(
        db, tenant_id, conflict["id"], resolution="keep_both", resolved_by=user_id,
    )
    assert resolved["resolution"] == "keep_both"
    statuses = {
        str(row["status"])
        for row in db.execute("SELECT status FROM facts").fetchall()
    }
    assert statuses == {"active"}
    assert len(list_facts(db, tenant_id, user_id)) == 2


def test_memory_candidate_lifecycle(tenant):
    account, db, _ = tenant
    tenant_id, user_id = account["user"]["tenant_id"], account["user"]["id"]

    candidate_id = memory_governance.propose_memory_candidate(
        db, tenant_id, user_id,
        content="回答时优先给出结论", kind="feedback", confidence=0.6,
        extractor="llm-v1", model="doubao-pro",
    )
    db.commit()
    assert candidate_id
    assert memory_governance.propose_memory_candidate(
        db, tenant_id, user_id, content="回答时优先给出结论", kind="feedback",
    ) is None  # 幂等

    pending = memory_governance.list_memory_candidates(db, tenant_id, user_id=user_id)
    assert len(pending) == 1 and pending[0]["model"] == "doubao-pro"

    decided = memory_governance.decide_memory_candidate(
        db, tenant_id, candidate_id, approve=True, decided_by=user_id,
    )
    assert decided["status"] == "approved" and decided["promoted_memory_id"]
    row = db.execute(
        "SELECT source,tx_to FROM agent_memories WHERE id=?", (decided["promoted_memory_id"],),
    ).fetchone()
    assert str(row["source"]) == "extracted" and row["tx_to"] is None
    with pytest.raises(ValueError):
        memory_governance.decide_memory_candidate(db, tenant_id, candidate_id, approve=False)


def test_memory_revise_keeps_history_for_replay(tenant):
    from services.agent_runtime import memory as memory_service

    account, db, _ = tenant
    tenant_id, user_id = account["user"]["tenant_id"], account["user"]["id"]
    old_id = memory_service.store_memory(db, tenant_id, user_id, "每周五下午做版本回归", kind="project")
    db.commit()

    new_id = memory_service.revise_memory(
        db, tenant_id, user_id, old_id, "每周五下午做版本回归与压测", kind="project",
    )
    db.commit()

    old = db.execute(
        "SELECT content,status,tx_to,valid_to,superseded_by FROM agent_memories WHERE id=?", (old_id,),
    ).fetchone()
    new = db.execute(
        "SELECT content,status,tx_to FROM agent_memories WHERE id=?", (new_id,),
    ).fetchone()
    # 旧版本保留原内容供审计回放，只收口 tx 窗口并指向新版本
    assert old["content"] == "每周五下午做版本回归"
    assert str(old["status"]) == "superseded"
    assert old["tx_to"] is not None and old["valid_to"] is not None
    assert str(old["superseded_by"]) == new_id
    assert new["content"] == "每周五下午做版本回归与压测" and str(new["status"]) == "active"
    assert new["tx_to"] is None

    assert [item["content"] for item in memory_service.load_memories(db, tenant_id, user_id)] == [
        "每周五下午做版本回归与压测",
    ]
    with pytest.raises(LookupError):
        memory_service.revise_memory(db, tenant_id, user_id, old_id, "再改一次")


def test_memory_api_revise_and_delete_close_tx_window():
    from fastapi.testclient import TestClient

    from conftest import issue_token, register_account
    from services.agent_runtime import memory as memory_service
    from services.api.main import app

    account = register_account("Memory Lifecycle Tenant")
    tenant_id, user_id = account["user"]["tenant_id"], account["user"]["id"]
    db = database.connect(tenant_id)
    try:
        memory_id = memory_service.store_memory(db, tenant_id, user_id, "发布流程需要双人审批")
        db.commit()
        token = issue_token(user_id, tenant_id)

        with TestClient(app) as client:
            revised = client.patch(
                f"/api/memories/{memory_id}",
                headers={"Authorization": f"Bearer {token}"},
                json={"content": "发布流程需要双人审批并留存记录"},
            )
            deleted = client.delete(
                f"/api/memories/{revised.json()['id']}",
                headers={"Authorization": f"Bearer {token}"},
            )
        assert revised.status_code == 200
        body = revised.json()
        assert body["id"] != memory_id and body["superseded_by"] is None
        assert deleted.status_code == 204

        rows = {
            str(row["id"]): dict(row)
            for row in db.execute(
                "SELECT id,status,tx_to,superseded_by,content FROM agent_memories "
                "WHERE tenant_id=? AND user_id=?",
                (tenant_id, user_id),
            ).fetchall()
        }
        old = rows[memory_id]
        new = rows[body["id"]]
        assert str(old["status"]) == "superseded" and str(old["superseded_by"]) == body["id"]
        assert old["tx_to"] is not None
        assert str(new["status"]) == "deleted" and new["tx_to"] is not None
        assert new["content"] == "发布流程需要双人审批并留存记录"
    finally:
        db.close()
