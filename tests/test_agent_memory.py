"""Agent Memory v1: explicit storage, extraction, scope and expiry."""
from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta

from services.agent_runtime import memory as memory_service
from services.api import database


def _headers(account: dict) -> dict:
    return {"Authorization": f"Bearer {account['access_token']}"}


def test_memory_api_is_owner_scoped_and_soft_deleted():
    from fastapi.testclient import TestClient

    from conftest import issue_token, register_account
    from services.api.main import app

    account = register_account("Memory Tenant")
    tenant_id = account["user"]["tenant_id"]
    peer_id = str(uuid.uuid4())
    db = database.connect(tenant_id)
    try:
        db.execute(
            "INSERT INTO users(id,tenant_id,email,display_name,password_hash) VALUES(?,?,'peer-memory@example.test','Peer','h')",
            (peer_id, tenant_id),
        )
        db.commit()
    finally:
        db.close()

    with TestClient(app) as client:
        created = client.post(
            "/api/memories",
            headers=_headers(account),
            json={"content": "我偏好简洁回答", "kind": "preference"},
        )
        assert created.status_code == 201
        memory_id = created.json()["id"]

        duplicate = client.post(
            "/api/memories",
            headers=_headers(account),
            json={"content": "我偏好简洁回答", "kind": "preference"},
        )
        assert duplicate.status_code == 409

        mine = client.get("/api/memories/me", headers=_headers(account))
        assert [item["content"] for item in mine.json()] == ["我偏好简洁回答"]

        peer_headers = {"Authorization": f"Bearer {issue_token(peer_id, tenant_id)}"}
        assert client.get("/api/memories/me", headers=peer_headers).json() == []
        assert client.get("/api/memories", headers=peer_headers).status_code == 403

        admin_list = client.get("/api/memories", headers=_headers(account))
        assert admin_list.status_code == 200
        assert admin_list.json()[0]["user_email"]

        deleted = client.delete(f"/api/memories/{memory_id}", headers=_headers(account))
        assert deleted.status_code == 204
        assert client.get("/api/memories/me", headers=_headers(account)).json() == []
        assert client.delete(f"/api/memories/{memory_id}", headers=peer_headers).status_code == 403


def test_extracted_memories_are_deduplicated_and_injected():
    from conftest import register_account

    account = register_account("Memory Context Tenant")
    tenant_id, user_id = account["user"]["tenant_id"], account["user"]["id"]
    db = database.connect(tenant_id)
    try:
        written = memory_service.remember_from_question(
            db, tenant_id, user_id, None, None, None,
            "记住：回答必须引用原文。我的偏好是简洁。",
        )
        assert written == 2
        again = memory_service.remember_from_question(
            db, tenant_id, user_id, None, None, None,
            "记住：回答必须引用原文。",
        )
        assert again == 0
        context = memory_service.memory_context(db, tenant_id, user_id)
        assert "回答必须引用原文" in context
        assert "简洁" in context
        assert "# 长期记忆" in context

        overlap = memory_service.extract_candidates("记住：以后回答先给结论。")
        assert [item["content"] for item in overlap] == ["以后回答先给结论"]

        expired = memory_service.store_memory(
            db, tenant_id, user_id, "这条已经过期",
            agent_id=None, expires_at=datetime.now(UTC) - timedelta(seconds=1),
        )
        assert expired
        assert "这条已经过期" not in memory_service.memory_context(db, tenant_id, user_id)
    finally:
        db.close()


def test_memory_scope_is_user_and_agent_aware():
    from fastapi.testclient import TestClient

    from conftest import issue_token, register_account
    from services.api.main import app

    account = register_account("Memory Agent Tenant")
    other = register_account("Memory Other Tenant")
    tenant_id, user_id = account["user"]["tenant_id"], account["user"]["id"]
    with TestClient(app) as client:
        agent_id = client.get("/api/agents", headers=_headers(account)).json()[0]["id"]
        assert client.post(
            "/api/memories",
            headers=_headers(account),
            json={"content": "全局记忆：称呼我为老王", "kind": "preference"},
        ).status_code == 201
        assert client.post(
            "/api/memories",
            headers=_headers(account),
            json={"content": "Agent 记忆：先查政策库", "kind": "instruction", "agent_id": agent_id},
        ).status_code == 201
        mine = client.get("/api/memories/me", headers=_headers(account)).json()
        assert {item["content"] for item in mine} == {"全局记忆：称呼我为老王", "Agent 记忆：先查政策库"}

    db = database.connect(tenant_id)
    try:
        global_only = memory_service.load_memories(db, tenant_id, user_id)
        with_agent = memory_service.load_memories(db, tenant_id, user_id, agent_id)
        assert [item["content"] for item in global_only] == ["全局记忆：称呼我为老王"]
        assert {item["content"] for item in with_agent} == {
            "全局记忆：称呼我为老王", "Agent 记忆：先查政策库",
        }
    finally:
        db.close()

    other_db = database.connect(other["user"]["tenant_id"])
    try:
        assert memory_service.load_memories(other_db, other["user"]["tenant_id"], user_id) == []
    finally:
        other_db.close()


def test_near_duplicate_memory_replaces_the_older_row():
    from conftest import register_account

    account = register_account("Memory Supersede Tenant")
    tenant_id, user_id = account["user"]["tenant_id"], account["user"]["id"]
    db = database.connect(tenant_id)
    try:
        older = memory_service.store_memory(
            db, tenant_id, user_id, "每周五下午做版本回归", kind="project",
        )
        newer = memory_service.store_memory(
            db, tenant_id, user_id, "每周五下午做版本回归与压测", kind="project",
        )
        db.commit()
        assert older and newer and older != newer
        statuses = {
            str(row["id"]): dict(row)
            for row in db.execute(
                "SELECT id,status,tx_to,superseded_by FROM agent_memories WHERE tenant_id=? AND user_id=?",
                (tenant_id, user_id),
            ).fetchall()
        }
        assert statuses[older]["status"] == "superseded"
        assert statuses[older]["tx_to"] is not None
        assert str(statuses[older]["superseded_by"]) == newer
        assert statuses[newer]["status"] == "active"
        assert statuses[newer]["tx_to"] is None
        assert [item["content"] for item in memory_service.load_memories(db, tenant_id, user_id)] == [
            "每周五下午做版本回归与压测",
        ]
    finally:
        db.close()


def test_extracted_memory_never_replaces_an_explicit_one():
    from conftest import register_account

    account = register_account("Memory Explicit Tenant")
    tenant_id, user_id = account["user"]["tenant_id"], account["user"]["id"]
    db = database.connect(tenant_id)
    try:
        explicit = memory_service.store_memory(
            db, tenant_id, user_id, "回答必须引用原文", kind="feedback",
        )
        extracted = memory_service.store_memory(
            db, tenant_id, user_id, "回答必须引用原文并标注页码", kind="feedback",
            source="extracted",
        )
        db.commit()
        assert explicit and extracted
        assert {item["content"] for item in memory_service.load_memories(db, tenant_id, user_id)} == {
            "回答必须引用原文", "回答必须引用原文并标注页码",
        }
    finally:
        db.close()


def test_recall_explains_why_a_memory_was_chosen():
    """召回要能回答「为什么这条进了上下文」：命中词、分数与常驻理由。"""
    from datetime import UTC, datetime, timedelta

    from services.agent_runtime.memory import rank_memories

    now = datetime.now(UTC)
    memories = [
        {"id": "m1", "kind": "preference", "content": "每周五下午做版本回归", "confidence": 0.9, "created_at": now},
        {"id": "m2", "kind": "project", "content": "CRM 系统使用 PostgreSQL 16", "confidence": 0.5, "created_at": now},
    ]

    chosen = rank_memories(memories, "周五的版本回归怎么安排", limit=2)
    assert chosen
    matched = [item for item in chosen if item["id"] == "m1"][0]
    assert matched["selection"]["reason"] == "matched"
    assert matched["selection"]["score"] > 0
    assert "周五" in matched["selection"]["matched"] or "回归" in matched["selection"]["matched"]

    # 与问题无关的项目记忆不进入召回，也就不需要解释。
    assert all(item["id"] != "m2" for item in chosen)


def test_a_pinned_memory_without_term_overlap_is_marked_as_pinned():
    from datetime import UTC, datetime, timedelta

    from services.agent_runtime.memory import rank_memories

    # 置信度低且较旧：相关性分数不足以入选，只有「稳定偏好常驻」规则能救它。
    old = datetime.now(UTC) - timedelta(days=400)
    memories = [
        {"id": "m1", "kind": "user", "content": "回复请用中文", "confidence": 0.0, "created_at": old},
    ]
    chosen = rank_memories(memories, "如何配置对象存储", limit=3)
    assert chosen[0]["selection"]["reason"] == "pinned_kind"
