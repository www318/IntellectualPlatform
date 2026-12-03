"""IPX Context：上下文组装（来源标注、预算、隔离）与企业规范维护。"""
from __future__ import annotations

import uuid

import pytest
from fastapi.testclient import TestClient

from conftest import issue_token, register_account
from services.api import database
from services.api.main import app
from services.context_engine.bundle import build_context, list_conventions


def _headers(account: dict) -> dict:
    return {"Authorization": f"Bearer {account['access_token']}"}


def _tenant(account: dict) -> str:
    return account["user"]["tenant_id"]


def _user(account: dict) -> str:
    return account["user"]["id"]


def _create(client: TestClient, account: dict, **payload):
    body = {"title": "数据库迁移", "content": "所有数据库修改必须使用 Flyway 迁移。"}
    body.update(payload)
    return client.post("/api/context/conventions", json=body, headers=_headers(account))


@pytest.fixture()
def account():
    return register_account("Bundle Tenant")


def _document(db, tenant_id: str, kb_id: str, user_id: str, content: str, filename: str) -> str:
    document_id = str(uuid.uuid4())
    db.execute(
        "INSERT INTO documents(id,tenant_id,knowledge_base_id,filename,media_type,content,byte_size,"
        "version,status,checksum,created_by) VALUES(?,?,?,?,'text/markdown',?,?,1,'indexed',?,?)",
        (document_id, tenant_id, kb_id, filename, content, len(content.encode()), uuid.uuid4().hex, user_id),
    )
    db.commit()
    return document_id


def test_convention_is_injected_with_its_source(account):
    with TestClient(app) as client:
        created = _create(client, account)
        assert created.status_code == 201
    db = database.connect(_tenant(account))
    try:
        bundle = build_context(db, _tenant(account), "新增一个接口", _user(account))
        text = bundle.prompt_text()
        assert "## 企业规范" in text
        assert "Flyway" in text
        assert "来源：规范「数据库迁移」" in text
        # 规划与回答共享同一份规范，但事实行只进入检索提示词，不重复注入。
        assert "Flyway" in bundle.instructions
        assert bundle.facts_lines == []
    finally:
        db.close()


def test_experience_and_convention_are_separate_sections(account):
    with TestClient(app) as client:
        _create(client, account)
        _create(client, account, kind="experience", title="Kafka 排障",
                content="连接超时先检查 broker advertised.listeners。")
    db = database.connect(_tenant(account))
    try:
        bundle = build_context(db, _tenant(account), "", _user(account))
        assert [item.text.split("：")[0] for item in bundle.section("conventions")] == ["数据库迁移"]
        assert [item.text.split("：")[0] for item in bundle.section("experience")] == ["Kafka 排障"]
        assert "## 历史经验" in bundle.prompt_text()
    finally:
        db.close()


def test_budget_truncates_and_reports_omissions(account):
    with TestClient(app) as client:
        for index in range(3):
            assert _create(
                client, account, title=f"规范{index}", content="规则" * 600,
            ).status_code == 201
    db = database.connect(_tenant(account))
    try:
        bundle = build_context(db, _tenant(account), "", _user(account), budget={"conventions": 300})
        kept = bundle.section("conventions")
        assert len(kept) == 1
        assert kept[0].text.endswith("…")
        assert bundle.dropped["conventions"] == 2
        assert "另有 2 条因上下文预算被省略" in bundle.prompt_text()
    finally:
        db.close()


def test_memories_are_loaded_as_preferences(account):
    from services.agent_runtime.memory import store_memory

    db = database.connect(_tenant(account))
    try:
        store_memory(db, _tenant(account), _user(account), "回答时给出详细源码分析")
        db.commit()
        bundle = build_context(db, _tenant(account), "看看这个模块", _user(account))
        preferences = bundle.section("preferences")
        assert [item.text for item in preferences] == ["[preference] 回答时给出详细源码分析"]
        assert preferences[0].source.startswith("记忆 ")
    finally:
        db.close()


def test_facts_respect_the_retrieval_switch(account, monkeypatch):
    from services.api.context_facts import extract_and_store

    db = database.connect(_tenant(account))
    kb_id = str(uuid.uuid4())
    db.execute(
        "INSERT INTO knowledge_bases(id,tenant_id,name,created_by) VALUES(?,?,'KB',?)",
        (kb_id, _tenant(account), _user(account)),
    )
    db.commit()
    content = "张三负责 IPX 项目，自 2025 年 1 月起。"
    document_id = _document(db, _tenant(account), kb_id, _user(account), content, "a.md")
    extract_and_store(db, _tenant(account), document_id, content)
    try:
        monkeypatch.delenv("IPX_CONTEXT_FACTS_RETRIEVAL", raising=False)
        assert build_context(db, _tenant(account), "张三负责什么", _user(account)).facts_lines == []

        monkeypatch.setenv("IPX_CONTEXT_FACTS_RETRIEVAL", "true")
        bundle = build_context(db, _tenant(account), "张三负责什么", _user(account))
        assert any("张三" in line and "a.md" in line for line in bundle.facts_lines)
        # 事实自带文档来源，因此不再叠加第二层来源标注。
        assert all(item.source == "" for item in bundle.section("facts"))
    finally:
        db.close()


def test_conventions_are_isolated_between_tenants(account):
    intruder = register_account("Bundle Intruder")
    with TestClient(app) as client:
        _create(client, account)
        assert client.get("/api/context/conventions", headers=_headers(intruder)).json() == []
    db = database.connect(_tenant(intruder))
    try:
        assert list_conventions(db, _tenant(intruder), _user(intruder)) == []
        assert build_context(db, _tenant(intruder), "", _user(intruder)).empty
    finally:
        db.close()


def test_convention_crud_and_archive(account):
    with TestClient(app) as client:
        created = _create(client, account).json()
        listed = client.get("/api/context/conventions", headers=_headers(account)).json()
        assert [item["title"] for item in listed] == ["数据库迁移"]
        assert _create(client, account).status_code == 409, "同名规范不允许重复写入"

        updated = client.patch(
            f"/api/context/conventions/{created['id']}", json={"priority": 90},
            headers=_headers(account),
        )
        assert updated.status_code == 200
        archived = client.patch(
            f"/api/context/conventions/{created['id']}", json={"status": "archived"},
            headers=_headers(account),
        )
        assert archived.status_code == 200
        assert client.get("/api/context/conventions", headers=_headers(account)).json() == []
        assert len(client.get(
            "/api/context/conventions?include_archived=true", headers=_headers(account),
        ).json()) == 1

        removed = client.delete(f"/api/context/conventions/{created['id']}", headers=_headers(account))
        assert removed.status_code == 200
        assert client.delete(
            f"/api/context/conventions/{created['id']}", headers=_headers(account),
        ).status_code == 404


def test_scope_narrows_visibility_to_the_calling_agent(account):
    db = database.connect(_tenant(account))
    try:
        agent_row = db.execute(
            "SELECT id FROM agent_definitions WHERE tenant_id=? AND name='Knowledge Assistant'",
            (_tenant(account),),
        ).fetchone()
        agent_id = str(agent_row["id"])
    finally:
        db.close()
    with TestClient(app) as client:
        created = _create(client, account, scope="agent", agent_id=agent_id, title="Agent 专属")
        assert created.status_code == 201
        missing_target = _create(client, account, scope="agent", title="缺少 Agent")
        assert missing_target.status_code == 422

    db = database.connect(_tenant(account))
    try:
        with_agent = build_context(db, _tenant(account), "", _user(account), agent_id)
        assert [item.text.split("：")[0] for item in with_agent.section("conventions")] == ["Agent 专属"]
        without_agent = build_context(db, _tenant(account), "", _user(account))
        assert without_agent.section("conventions") == ()
    finally:
        db.close()


def test_non_admin_cannot_manage_conventions(account):
    member_id = str(uuid.uuid4())
    db = database.connect()
    try:
        db.execute(
            "INSERT INTO users(id,tenant_id,email,display_name,password_hash) VALUES(?,?,?,?,?)",
            (member_id, _tenant(account), f"member-{member_id[:8]}@example.test", "Member", "x"),
        )
        db.commit()
    finally:
        db.close()
    member = {"access_token": issue_token(member_id, _tenant(account))}
    with TestClient(app) as client:
        assert _create(client, member).status_code == 403


def test_bundle_endpoint_exposes_sections_and_sources(account):
    with TestClient(app) as client:
        _create(client, account)
        payload = client.get(
            "/api/context/bundle?question=新增接口", headers=_headers(account),
        ).json()
        assert payload["empty"] is False
        assert payload["sections"]["conventions"]["count"] == 1
        assert payload["items"][0]["source"] == "规范「数据库迁移」"
        assert "## 企业规范" in payload["prompt"]


def test_knowledge_answer_uses_the_bundle(account, monkeypatch):
    """问答链路与规划链路使用同一份上下文，事实只走检索参数，不重复注入。"""
    from services.api.routers import common
    from services.harness_plugins import rag_knowledge

    captured: dict = {}
    monkeypatch.setattr(rag_knowledge, "hybrid_retrieve", lambda *args, **kwargs: [])

    def fake_answer(db_, tenant_, question_, hits, **kwargs):
        captured.update(kwargs)
        return {"answer": "ok", "citations": [], "mode": "test"}

    monkeypatch.setattr(rag_knowledge, "generate_answer", fake_answer)
    with TestClient(app) as client:
        assert _create(client, account).status_code == 201
    db = database.connect(_tenant(account))
    try:
        kb_id = str(uuid.uuid4())
        db.execute(
            "INSERT INTO knowledge_bases(id,tenant_id,name,created_by) VALUES(?,?,'KB',?)",
            (kb_id, _tenant(account), _user(account)),
        )
        db.commit()
        common.knowledge_answer(db, _tenant(account), kb_id, "新增接口", 5, _user(account))
        assert "Flyway" in captured["instructions"]
        assert captured["facts"] == []
    finally:
        db.close()


def test_estimate_tokens_counts_cjk_per_character_and_latin_by_ratio():
    from services.context_engine.bundle import estimate_tokens, tokens_for_chars

    # 中日韩按字计：四个汉字就是四个 token，不受模型影响。
    assert estimate_tokens("数据库迁移") == 5
    assert estimate_tokens("") == 0
    # 拉丁文按字符折算，已知模型比未知模型折算得更细。
    latin = "abcdefghijklmnopqrstuvwxyz" * 4
    assert estimate_tokens(latin, "gpt-4o") == 26
    assert estimate_tokens(latin, "qwen-max") > estimate_tokens(latin, "gpt-4o")
    assert tokens_for_chars(4000, "gpt-4o") == 1000


def test_the_bill_reports_every_section_even_when_empty(account):
    bundle = build_context(database.connect(_tenant(account)), _tenant(account), "迁移流程", _user(account))
    bill = bundle.bill()

    names = [section["section"] for section in bill["sections"]]
    # 空段也要出现：账单缺行会让人以为那段根本没参与组装。
    assert names[:5] == ["conventions", "experience", "preferences", "facts", "skills"]
    assert bill["budget_tokens"] > 0
    assert bill["tokens"] <= bill["budget_tokens"]
    for section in bill["sections"]:
        assert section["budget_tokens"] > 0
        assert section["truncated"] is False


def test_the_bill_records_truncation_and_hit_reasons(account):
    client = TestClient(app)
    big = "所有数据库修改必须使用 Flyway 迁移，并且需要在评审中说明回滚方案。" * 90
    assert _create(client, account, title="迁移规范", content=big).status_code in (200, 201)

    db = database.connect(_tenant(account))
    try:
        bundle = build_context(db, _tenant(account), "迁移流程", _user(account))
        bill = bundle.bill()
        conventions = next(s for s in bill["sections"] if s["section"] == "conventions")
        assert conventions["items"] == 1
        assert conventions["truncated"] is True
        # 命中理由只解释来源，不复制正文。
        assert conventions["reasons"] and "常驻注入" in conventions["reasons"][0]
        assert big[:40] not in str(bill)
    finally:
        db.close()
