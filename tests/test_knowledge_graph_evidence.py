"""KG-04 关系证据：按来源写入、文档删除后状态重算与可重放。"""
from __future__ import annotations

import uuid

import pytest

from conftest import register_account
from services.api import database
from services.api.context_facts import extract_and_store, propagate_document_deletion


@pytest.fixture()
def tenant():
    account = register_account("KG Evidence Tenant")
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


def _document(db, tenant_id: str, kb_id: str, user_id: str, content: str, filename: str) -> str:
    document_id = str(uuid.uuid4())
    db.execute(
        "INSERT INTO documents(id,tenant_id,knowledge_base_id,filename,media_type,content,"
        "byte_size,version,status,checksum,created_by) "
        "VALUES(?,?,?,?,'text/markdown',?,?,1,'indexed',?,?)",
        (
            document_id, tenant_id, kb_id, filename, content,
            len(content.encode()), uuid.uuid4().hex, user_id,
        ),
    )
    db.commit()
    return document_id


def _relation(db, tenant_id: str) -> dict:
    row = db.execute(
        "SELECT id,status FROM entity_relations WHERE tenant_id=? AND relation='RESPONSIBLE_FOR'",
        (tenant_id,),
    ).fetchone()
    assert row is not None
    return {"id": str(row["id"]), "status": row["status"]}


def test_relation_evidence_is_written_per_source_and_survives_partial_deletion(tenant):
    account, db, kb_id = tenant
    tenant_id, user_id = account["user"]["tenant_id"], account["user"]["id"]
    content = "张三负责 IPX 项目，自 2025 年 1 月起。"
    first = _document(db, tenant_id, kb_id, user_id, content, "a.md")
    second = _document(db, tenant_id, kb_id, user_id, content, "b.md")

    extract_and_store(db, tenant_id, first, content)
    extract_and_store(db, tenant_id, second, content)

    relation = _relation(db, tenant_id)
    evidence = db.execute(
        "SELECT document_id,excerpt,status FROM entity_relation_evidence "
        "WHERE tenant_id=? AND relation_id=? ORDER BY document_id",
        (tenant_id, relation["id"]),
    ).fetchall()
    assert len(evidence) == 2
    assert {str(row["document_id"]) for row in evidence} == {first, second}
    assert all(row["excerpt"] for row in evidence)
    assert relation["status"] == "ACTIVE"

    # 删除一个来源：关系仍由另一份文档支撑。
    db.execute("DELETE FROM documents WHERE tenant_id=? AND id=?", (tenant_id, first))
    propagate_document_deletion(db, tenant_id, first, relation_ids=[relation["id"]])
    db.commit()
    assert db.execute(
        "SELECT status FROM entity_relations WHERE id=?", (relation["id"],),
    ).fetchone()["status"] == "ACTIVE"
    assert db.execute(
        "SELECT count(*) AS n FROM entity_relation_evidence WHERE relation_id=?",
        (relation["id"],),
    ).fetchone()["n"] == 1

    # 删除最后一个来源：关系证据为空，状态重算为 RETRACTED。
    db.execute("DELETE FROM documents WHERE tenant_id=? AND id=?", (tenant_id, second))
    cleanup = propagate_document_deletion(db, tenant_id, second, relation_ids=[relation["id"]])
    db.commit()
    assert cleanup["relations_retracted"] == 1
    assert db.execute(
        "SELECT status FROM entity_relations WHERE id=?", (relation["id"],),
    ).fetchone()["status"] == "RETRACTED"


def test_reindexing_same_document_updates_evidence_instead_of_duplicating(tenant):
    account, db, kb_id = tenant
    tenant_id, user_id = account["user"]["tenant_id"], account["user"]["id"]
    content = "张三负责 IPX 项目，自 2025 年 1 月起。"
    document_id = _document(db, tenant_id, kb_id, user_id, content, "a.md")

    extract_and_store(db, tenant_id, document_id, content)
    extract_and_store(db, tenant_id, document_id, content)

    relation = _relation(db, tenant_id)
    rows = db.execute(
        "SELECT excerpt,excerpt_hash FROM entity_relation_evidence "
        "WHERE tenant_id=? AND relation_id=? AND document_id=?",
        (tenant_id, relation["id"], document_id),
    ).fetchall()
    assert len(rows) == 1
    assert len(rows[0]["excerpt_hash"]) == 64
