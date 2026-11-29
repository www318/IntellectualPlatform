"""IPX Context：时序事实抽取、取代、ACL 与查询 API。"""
from __future__ import annotations

import uuid
from datetime import UTC, datetime

import pytest

from services.api import database
from services.api.context_facts import extract_and_store, facts_for_question, list_facts


@pytest.fixture()
def tenant():
    from conftest import register_account

    account = register_account("Context Tenant")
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


def test_rules_extract_responsibility_with_start_date():
    from packages.context_engine import extract_facts

    facts = extract_facts(
        "张三负责 IPX 项目，自 2025 年 1 月起。",
        default_from=datetime(2024, 1, 1, tzinfo=UTC),
    )
    assert len(facts) == 1
    fact = facts[0]
    assert (fact.subject, fact.predicate, fact.object) == ("张三", "RESPONSIBLE_FOR", "IPX 项目")
    assert fact.valid_from == datetime(2025, 1, 1, tzinfo=UTC)
    assert fact.valid_to is None


def test_new_fact_supersedes_old_and_as_of_still_sees_it(tenant):
    account, db, kb_id = tenant
    tenant_id, user_id = account["user"]["tenant_id"], account["user"]["id"]
    first_content = "张三负责 IPX 项目，自 2025 年 1 月起。"
    second_content = "李四负责 IPX 项目，自 2026 年 3 月起。"
    first = _document(db, tenant_id, kb_id, user_id, first_content, "a.md")
    second = _document(db, tenant_id, kb_id, user_id, second_content, "b.md")

    extract_and_store(db, tenant_id, first, first_content)
    extract_and_store(db, tenant_id, second, second_content)

    current = list_facts(db, tenant_id, user_id)
    assert [fact["subject"] for fact in current] == ["李四"]

    historical = list_facts(db, tenant_id, user_id, as_of=datetime(2025, 6, 1, tzinfo=UTC))
    assert [fact["subject"] for fact in historical] == ["张三"]
    assert historical[0]["valid_to"] == datetime(2026, 3, 1, tzinfo=UTC)

    rows = db.execute("SELECT status FROM facts ORDER BY valid_from").fetchall()
    assert [row["status"] for row in rows] == ["superseded", "active"]


def test_fact_visibility_requires_all_evidence_documents(tenant):
    from packages.connector_hub.models import AclEntry
    from services.api.document_acl import replace_document_acl

    account, db, kb_id = tenant
    tenant_id, owner = account["user"]["tenant_id"], account["user"]["id"]
    other = str(uuid.uuid4())
    db.execute(
        "INSERT INTO users(id,tenant_id,email,display_name,password_hash) VALUES(?,?,'o@example.test','O','h')",
        (other, tenant_id),
    )
    db.commit()
    content = "张三负责 IPX 项目，自 2025 年 1 月起。"
    document_id = _document(db, tenant_id, kb_id, owner, content, "a.md")
    extract_and_store(db, tenant_id, document_id, content)
    replace_document_acl(db, tenant_id, document_id, [AclEntry("user", other)])

    assert list_facts(db, tenant_id, owner) == []
    visible = list_facts(db, tenant_id, other)
    assert len(visible) == 1
    assert visible[0]["evidence"][0]["filename"] == "a.md"


def test_facts_for_question_matches_the_object_entity(tenant):
    account, db, kb_id = tenant
    tenant_id, user_id = account["user"]["tenant_id"], account["user"]["id"]
    content = "张三负责 IPX 项目，自 2025 年 1 月起。"
    document_id = _document(db, tenant_id, kb_id, user_id, content, "a.md")
    extract_and_store(db, tenant_id, document_id, content)

    lines = facts_for_question(db, tenant_id, user_id, "谁负责 IPX 项目？")
    assert lines and "张三" in lines[0] and "a.md" in lines[0]


def test_context_facts_api_exposes_temporal_query(tenant):
    from fastapi.testclient import TestClient

    from conftest import issue_token
    from services.api.main import app

    account, db, kb_id = tenant
    tenant_id, user_id = account["user"]["tenant_id"], account["user"]["id"]
    content = "张三负责 IPX 项目，自 2025 年 1 月起。"
    document_id = _document(db, tenant_id, kb_id, user_id, content, "a.md")
    extract_and_store(db, tenant_id, document_id, content)
    token = issue_token(user_id, tenant_id)

    with TestClient(app) as client:
        response = client.get(
            "/api/context/facts",
            headers={"Authorization": f"Bearer {token}"},
            params={"entity": "IPX 项目"},
        )
        entities = client.get(
            "/api/context/entities",
            headers={"Authorization": f"Bearer {token}"},
            params={"q": "IPX"},
        )

    assert response.status_code == 200
    body = response.json()
    assert len(body) == 1 and body[0]["subject"] == "张三"
    assert body[0]["evidence"][0]["filename"] == "a.md"
    assert entities.status_code == 200 and any(item["name"] == "IPX 项目" for item in entities.json())
