"""Batch 3 · P0：检索路径统一租户过滤（Retrieval Security）与文档 ACL 集成。

覆盖：
- ``tenant_of`` / ``ensure_tenant_rows``：检索入口规范化 + 出口 fail-closed 校验；
- ``load_memories`` / ``retrieve`` 拒绝非租户入参、出口混入他租户行即失败；
- ``retrieve(user_id=...)`` 内置文档 ACL 过滤（调用方忘过滤也泄露不了）；
- ``list_facts`` 事实可见性 = 证据文档 ACL（记忆/事实/文档权限一致）。
"""
from __future__ import annotations

import uuid

import pytest
from testlib import register_account

from services.api import database

pytestmark = pytest.mark.security


# ---------------------------------------------------------------- P0-1 统一租户过滤


def test_tenant_of_normalizes_and_rejects():
    from services.api.context_access import ContextAccess, ContextAccessError, tenant_of

    tenant_id = str(uuid.uuid4())
    assert tenant_of(tenant_id) == tenant_id
    assert tenant_of(ContextAccess.service(tenant_id)) == tenant_id
    with pytest.raises(ContextAccessError):
        tenant_of("not-a-uuid")
    with pytest.raises(ContextAccessError):
        tenant_of("")


def test_ensure_tenant_rows_fails_closed_on_cross_tenant_row():
    from services.api.context_access import ContextAccessError, ensure_tenant_rows

    tenant_id = str(uuid.uuid4())
    rows = [{"tenant_id": tenant_id, "content": "ok"}, {"content": "no tenant column"}]
    checked = ensure_tenant_rows(rows, tenant_id)
    assert len(checked) == 2

    poisoned = [{"tenant_id": str(uuid.uuid4()), "content": "other tenant"}]
    with pytest.raises(ContextAccessError):
        ensure_tenant_rows(poisoned, tenant_id)


def test_load_memories_rejects_garbage_tenant_and_isolates_users():
    from services.agent_runtime.memory import load_memories, store_memory
    from services.api.context_access import ContextAccessError

    account = register_account("Retrieval Uni Tenant")
    tenant_id, user_id = account["user"]["tenant_id"], account["user"]["id"]
    db = database.connect(tenant_id)
    try:
        store_memory(db, tenant_id, user_id, "用户喜欢黑色主题", kind="preference")
        with pytest.raises(ContextAccessError):
            load_memories(db, "'; DROP TABLE agent_memories;--", user_id, query="主题")
        recalled = load_memories(db, tenant_id, user_id, query="主题")
        assert all(item["tenant_id"] == tenant_id for item in recalled)
    finally:
        db.close()


# ---------------------------------------------------------------- P0-2 文档 ACL 集成


def _seed_document(db, tenant_id: str, user_id: str, filename: str) -> str:
    kb_id = str(uuid.uuid4())
    document_id = str(uuid.uuid4())
    db.execute(
        "INSERT INTO knowledge_bases(id,tenant_id,name,created_by) VALUES(?,?,?,?)",
        (kb_id, tenant_id, f"KB-{filename}", user_id),
    )
    db.execute(
        "INSERT INTO documents(id,tenant_id,knowledge_base_id,filename,media_type,content,byte_size,"
        "version,status,checksum,created_by) VALUES(?,?,?,?,'text/markdown','x',1,1,'indexed',?,?)",
        (document_id, tenant_id, kb_id, filename, uuid.uuid4().hex, user_id),
    )
    db.commit()
    return document_id


def _grant_doc_acl(db, tenant_id: str, document_id: str, user_id: str) -> None:
    db.execute(
        "INSERT INTO document_acl(tenant_id,document_id,subject_type,subject_id,permission) "
        "VALUES(?,?, 'user', ?, 'read')",
        (tenant_id, document_id, user_id),
    )
    db.commit()


def test_list_facts_respects_evidence_document_acl():
    from services.api.context_facts import extract_and_store, list_facts

    account_a = register_account("Fact ACL A")
    account_b = register_account("Fact ACL B")
    tenant_id = account_a["user"]["tenant_id"]
    owner, outsider = account_a["user"]["id"], account_b["user"]["id"]
    db = database.connect(tenant_id)
    try:
        document_id = _seed_document(db, tenant_id, owner, "acl-fact.md")
        extract_and_store(db, tenant_id, document_id, "李四负责 Ocean 项目，自 2025 年起。")

        # 文档 ACL 只授权 owner：outsider 连同租户用户也看不到该事实。
        _grant_doc_acl(db, tenant_id, document_id, owner)
        visible_owner = list_facts(db, tenant_id, owner, entity="李四")
        visible_outsider = list_facts(db, tenant_id, outsider, entity="李四")
        assert any("Ocean" in " ".join(str(v) for v in item.values()) for item in visible_owner)
        assert visible_outsider == []

        # 无 ACL 的文档（人工上传）保持租户内可见。
        doc2 = _seed_document(db, tenant_id, owner, "open-fact.md")
        extract_and_store(db, tenant_id, doc2, "王五负责 River 项目。")
        open_facts = list_facts(db, tenant_id, outsider, entity="王五")
        assert any("River" in " ".join(str(v) for v in item.values()) for item in open_facts)
    finally:
        db.close()


def test_retrieve_filters_by_document_acl_even_if_caller_forgets(monkeypatch):
    """retrieve 内置 ACL 过滤：外部只调一次 retrieve 也拿不到受限文档片段。"""
    from services.api import hybrid_retrieval

    account = register_account("Retrieval ACL Tenant")
    tenant_id, user_id = account["user"]["tenant_id"], account["user"]["id"]
    db = database.connect(tenant_id)
    try:
        granted = _seed_document(db, tenant_id, user_id, "open-hit.md")
        restricted = _seed_document(db, tenant_id, user_id, "restricted-hit.md")
        _grant_doc_acl(db, tenant_id, restricted, user_id)  # 只授权给 user_id
        stranger_token_user = str(uuid.uuid4())  # 无授权的另一用户

        def fake_hits(_db, _tenant, _kb, _question, _limit, **kwargs):
            return [
                {"text": "公开内容", "document_id": granted, "score": 0.9},
                {"text": "受限内容", "document_id": restricted, "score": 0.8},
            ]

        monkeypatch.setattr(hybrid_retrieval, "_retrieve_hits", fake_hits)

        for_me = hybrid_retrieval.retrieve(db, tenant_id, str(uuid.uuid4()), "问题", 5, user_id=user_id)
        for_stranger = hybrid_retrieval.retrieve(
            db, tenant_id, str(uuid.uuid4()), "问题", 5, user_id=stranger_token_user,
        )
        assert [hit["text"] for hit in for_me] == ["公开内容", "受限内容"]
        assert [hit["text"] for hit in for_stranger] == ["公开内容"]
    finally:
        db.close()
