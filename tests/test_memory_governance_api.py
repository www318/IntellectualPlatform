"""IPX Context Engine Phase 6：治理 API（候选审批/冲突裁决/别名建议）与 internal 管理面。"""
from __future__ import annotations

import uuid
from datetime import UTC, datetime

import pytest

from services.api import database, memory_governance


@pytest.fixture()
def tenant():
    from conftest import register_account

    account = register_account("Governance API Tenant")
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


def _client_and_token(account):
    from fastapi.testclient import TestClient

    from conftest import issue_token
    from services.api.main import app

    token = issue_token(account["user"]["id"], account["user"]["tenant_id"])
    return TestClient(app), token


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


def test_candidate_decision_endpoints_approve_and_reject(tenant):
    account, db, kb_id = tenant
    tenant_id, user_id = account["user"]["tenant_id"], account["user"]["id"]
    content = "张三负责 IPX 项目，自 2025 年 1 月起。"
    document_id = _document(db, tenant_id, kb_id, user_id, content, "a.md")
    good = memory_governance.propose_fact_candidate(
        db, tenant_id,
        subject="张三", predicate="RESPONSIBLE_FOR", object_value="IPX 项目",
        valid_from=datetime(2025, 1, 1, tzinfo=UTC),
        source_document_id=document_id, quote=content,
    )
    bad = memory_governance.propose_fact_candidate(
        db, tenant_id,
        subject="李四", predicate="RESPONSIBLE_FOR", object_value="采购",
        valid_from=datetime(2025, 2, 1, tzinfo=UTC),
    )
    db.commit()

    client, token = _client_and_token(account)
    with client:
        listed = client.get(
            "/api/context/candidates/facts",
            headers={"Authorization": f"Bearer {token}"},
        )
        approved = client.post(
            f"/api/context/candidates/facts/{good}/decision",
            headers={"Authorization": f"Bearer {token}"},
            json={"approve": True, "note": "确认"},
        )
        rejected = client.post(
            f"/api/context/candidates/facts/{bad}/decision",
            headers={"Authorization": f"Bearer {token}"},
            json={"approve": False, "note": "误抽"},
        )
        twice = client.post(
            f"/api/context/candidates/facts/{good}/decision",
            headers={"Authorization": f"Bearer {token}"},
            json={"approve": False},
        )
    assert listed.status_code == 200 and len(listed.json()) == 2
    assert approved.status_code == 200 and approved.json()["status"] == "approved"
    assert approved.json()["promoted_fact_id"]
    assert rejected.status_code == 200 and rejected.json()["status"] == "rejected"
    assert twice.status_code == 409


def test_conflict_endpoints_detect_dispute_and_resolve(tenant):
    from services.api.context_facts import extract_and_store, list_facts

    account, db, kb_id = tenant
    tenant_id, user_id = account["user"]["tenant_id"], account["user"]["id"]
    for content, filename in (
        ("张三担任技术总监，自 2025 年 1 月起。", "a.md"),
        ("张三担任产品总监，自 2025 年 1 月起。", "b.md"),
    ):
        document_id = _document(db, tenant_id, kb_id, user_id, content, filename)
        extract_and_store(db, tenant_id, document_id, content)

    client, token = _client_and_token(account)
    with client:
        detected = client.post("/api/context/conflicts/detect", headers={"Authorization": f"Bearer {token}"})
        listed = client.get("/api/context/conflicts", headers={"Authorization": f"Bearer {token}"})
        conflict = listed.json()[0]
        conflict_id = conflict["id"]
        disputed = client.post(
            f"/api/context/conflicts/{conflict_id}/dispute",
            headers={"Authorization": f"Bearer {token}"},
        )
        resolved = client.post(
            f"/api/context/conflicts/{conflict_id}/resolution",
            headers={"Authorization": f"Bearer {token}"},
            json={"resolution": "keep_b", "note": "以产品线为准"},
        )
    assert detected.status_code == 200 and detected.json()["opened"] == 1
    assert disputed.status_code == 200
    assert resolved.status_code == 200
    assert resolved.json()["resolution"] == "keep_b"
    assert resolved.json()["status"] == "resolved"
    # keep_b：fact_a 被收口，fact_b 恢复 active（a/b 顺序按 uuid 规范化，不断言具体对象）
    current = list_facts(db, tenant_id, user_id)
    assert [fact["object"] for fact in current] == [conflict["object_b"]]


def test_alias_suggestion_endpoints(tenant):
    from services.api.context_facts import extract_and_store

    account, db, kb_id = tenant
    tenant_id, user_id = account["user"]["tenant_id"], account["user"]["id"]
    for content, filename in (
        ("张三负责 IPX 项目，自 2025 年 1 月起。", "a.md"),
        ("李四负责 IPX，自 2025 年 1 月起。", "b.md"),
    ):
        document_id = _document(db, tenant_id, kb_id, user_id, content, filename)
        extract_and_store(db, tenant_id, document_id, content)

    client, token = _client_and_token(account)
    with client:
        suggestions = client.get(
            "/api/context/entities/alias-suggestions",
            headers={"Authorization": f"Bearer {token}"},
        )
        target = next(item for item in suggestions.json() if item["alias"] == "IPX")
        accepted = client.post(
            "/api/context/entities/alias-suggestions",
            headers={"Authorization": f"Bearer {token}"},
            json={"alias": "IPX", "entity_id": target["entity_id"]},
        )
    assert suggestions.status_code == 200
    assert accepted.status_code == 201 and accepted.json()["entity_id"] == target["entity_id"]
    row = db.execute(
        "SELECT entity_id FROM entity_aliases WHERE tenant_id=? AND alias='IPX'",
        (tenant_id,),
    ).fetchone()
    assert str(row["entity_id"]) == target["entity_id"]


def test_governance_endpoints_require_admin(tenant):
    account, db, _ = tenant
    tenant_id = account["user"]["tenant_id"]
    other = str(uuid.uuid4())
    db.execute(
        "INSERT INTO users(id,tenant_id,email,display_name,password_hash) VALUES(?,?,'m@example.test','M','h')",
        (other, tenant_id),
    )
    db.commit()

    from fastapi.testclient import TestClient

    from conftest import issue_token
    from services.api.main import app

    token = issue_token(other, tenant_id)
    with TestClient(app) as client:
        response = client.get(
            "/api/context/candidates/facts",
            headers={"Authorization": f"Bearer {token}"},
        )
    assert response.status_code == 403


def _signed_post(client, path: str, payload: dict, tenant_id: str):
    """按六元组 HMAC 签名原始 body 字节后发起 internal POST。"""
    import json

    from services.api.internal_auth import signed_headers

    raw = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    headers = signed_headers("POST", path, tenant_id=tenant_id, body=raw)
    headers["content-type"] = "application/json"
    return client.post(path, content=raw, headers=headers)


def test_internal_context_endpoints_require_hmac_and_extract(tenant, monkeypatch):
    monkeypatch.setenv("IPX_INTERNAL_HMAC_SECRET", "test-internal-secret")
    account, db, kb_id = tenant
    tenant_id, user_id = account["user"]["tenant_id"], account["user"]["id"]
    content = "张三负责 IPX 项目，自 2025 年 1 月起。"
    document_id = _document(db, tenant_id, kb_id, user_id, content, "a.md")

    client, _ = _client_and_token(account)
    with client:
        forbidden = client.post(
            "/internal/context/facts/extract",
            json={"tenant_id": tenant_id, "document_id": document_id, "content": content},
        )
        extracted = _signed_post(
            client,
            "/internal/context/facts/extract",
            {"tenant_id": tenant_id, "document_id": document_id, "content": content},
            tenant_id,
        )
        enqueued = _signed_post(
            client,
            "/internal/context/extractions",
            {
                "tenant_id": tenant_id, "user_id": user_id,
                "run_id": str(uuid.uuid4()), "conversation_id": None,
            },
            tenant_id,
        )
    assert forbidden.status_code == 403
    assert extracted.status_code == 200 and extracted.json()["written"] == 1
    assert enqueued.status_code == 202 and enqueued.json()["queued"] is True
