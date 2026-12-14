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
    from packages.fact_extraction import extract_facts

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


def test_alias_resolves_to_the_canonical_entity(tenant):
    from services.api.context_facts import add_alias

    account, db, kb_id = tenant
    tenant_id, user_id = account["user"]["tenant_id"], account["user"]["id"]
    first = "张三负责 IPX 项目，自 2025 年 1 月起。"
    document_id = _document(db, tenant_id, kb_id, user_id, first, "a.md")
    extract_and_store(db, tenant_id, document_id, first)
    target = db.execute("SELECT id FROM entities WHERE name='IPX 项目'").fetchone()["id"]
    add_alias(db, tenant_id, str(target), "IPX")

    second = "王五负责 IPX，自 2026 年 1 月起。"
    alias_document = _document(db, tenant_id, kb_id, user_id, second, "b.md")
    extract_and_store(db, tenant_id, alias_document, second)

    assert db.execute("SELECT count(*) AS c FROM entities WHERE name='IPX'").fetchone()["c"] == 0
    facts = list_facts(db, tenant_id, user_id, entity="IPX 项目")
    assert [fact["subject"] for fact in facts] == ["王五"]


def test_merge_moves_facts_records_alias_and_keeps_history(tenant):
    from services.api.context_facts import merge_entities

    account, db, kb_id = tenant
    tenant_id, user_id = account["user"]["tenant_id"], account["user"]["id"]
    old = "张三负责 IPX 项目，自 2025 年 1 月起。"
    new = "李四负责 IPX 平台，自 2026 年 1 月起。"
    for content, filename in ((old, "a.md"), (new, "b.md")):
        document_id = _document(db, tenant_id, kb_id, user_id, content, filename)
        extract_and_store(db, tenant_id, document_id, content)

    target = str(db.execute("SELECT id FROM entities WHERE name='IPX 项目'").fetchone()["id"])
    source = str(db.execute("SELECT id FROM entities WHERE name='IPX 平台'").fetchone()["id"])
    result = merge_entities(db, tenant_id, target, source)

    assert result["facts_repointed"] == 1
    # 合并是软合并：source 实体保留并标记 merged_into，支持后续撤销。
    source_row = db.execute(
        "SELECT status,merged_into_id FROM entities WHERE id=?", (source,),
    ).fetchone()
    assert source_row["status"] == "MERGED"
    assert str(source_row["merged_into_id"]) == target
    alias = db.execute("SELECT entity_id FROM entity_aliases WHERE alias='IPX 平台'").fetchone()
    assert str(alias["entity_id"]) == target

    current = list_facts(db, tenant_id, user_id, entity="IPX 项目")
    assert [fact["subject"] for fact in current] == ["李四"]
    lines = facts_for_question(db, tenant_id, user_id, "谁负责 IPX 项目？")
    assert any(line.startswith("李四") for line in lines)
    assert any("此前" in line and "张三" in line for line in lines)


def test_alias_api_requires_admin_and_links_the_entity(tenant):
    from fastapi.testclient import TestClient

    from conftest import issue_token
    from services.api.main import app

    account, db, kb_id = tenant
    tenant_id, user_id = account["user"]["tenant_id"], account["user"]["id"]
    content = "张三负责 IPX 项目，自 2025 年 1 月起。"
    document_id = _document(db, tenant_id, kb_id, user_id, content, "a.md")
    extract_and_store(db, tenant_id, document_id, content)
    target = str(db.execute("SELECT id FROM entities WHERE name='IPX 项目'").fetchone()["id"])
    token = issue_token(user_id, tenant_id)

    with TestClient(app) as client:
        response = client.post(
            f"/api/context/entities/{target}/aliases",
            headers={"Authorization": f"Bearer {token}"},
            json={"alias": "IPX"},
        )
    assert response.status_code == 201
    assert str(db.execute("SELECT entity_id FROM entity_aliases WHERE alias='IPX'").fetchone()["entity_id"]) == target
