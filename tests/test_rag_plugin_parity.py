"""P2: both knowledge surfaces run through the same RAG plugin."""
from __future__ import annotations

import asyncio
import uuid


def _seed():
    """Tenant, user, knowledge base, default Agent and one indexed document."""
    from services.api import database

    database.initialize()
    db = database.connect()
    tenant, user, kb = (str(uuid.uuid4()) for _ in range(3))
    db.execute("INSERT INTO tenants(id,name,slug) VALUES(?, 'Tenant', ?)", (tenant, tenant))
    db.execute(
        "INSERT INTO users(id,tenant_id,email,display_name,password_hash) "
        "VALUES(?,?,'rag@example.test','User','hash')",
        (user, tenant),
    )
    db.execute(
        "INSERT INTO knowledge_bases(id,tenant_id,name,created_by) VALUES(?,?,'Knowledge',?)",
        (kb, tenant, user),
    )
    database.seed_agent_platform(db, tenant, user)
    db.execute(
        "INSERT INTO documents(id,tenant_id,knowledge_base_id,filename,media_type,content,byte_size,status,created_by) "
        "VALUES(?,?,?,'deploy.txt','text/plain',?,'60','indexed',?)",
        (
            str(uuid.uuid4()), tenant, kb,
            "Deploy with a signed release and verify the health endpoint.", user,
        ),
    )
    db.commit()
    return db, tenant, user, kb


class _FakeClient:
    model = "test-model"

    def complete(self, messages, **kwargs):
        from services.model_gateway.client import ChatResult

        return ChatResult(text="ok", model=self.model)


def test_rag_answer_uses_step_scoped_database_override(monkeypatch):
    from types import SimpleNamespace

    from services.harness_plugins import rag_knowledge

    run_db, step_db = object(), object()
    seen: list[object] = []
    rag = rag_knowledge.KnowledgeRag(
        db=run_db, tenant_id="tenant", kb_id="kb", client=_FakeClient(),
    )
    monkeypatch.setattr(
        rag_knowledge, "hybrid_retrieve",
        lambda db, *args, **kwargs: seen.append(db) or [{"document_id": "doc"}],
    )
    monkeypatch.setattr(
        rag_knowledge, "filter_visible_hits",
        lambda db, _tenant, _user, hits: seen.append(db) or hits,
    )
    monkeypatch.setattr(
        rag_knowledge, "build_context",
        lambda db, *_args: seen.append(db) or SimpleNamespace(facts_lines=[], instructions="", items=[]),
    )
    monkeypatch.setattr(
        rag_knowledge, "generate_answer",
        lambda db, *_args, **_kwargs: seen.append(db) or {"answer": "grounded", "citations": []},
    )

    answer = rag.answer("question", 3, db=step_db)

    assert answer["answer"] == "grounded"
    assert seen == [step_db] * 4


def _citations(payload: dict) -> list[tuple[str, int]]:
    return [
        (str(item.get("document_id")), int(item.get("chunk_index", 0)))
        for item in payload.get("citations") or []
    ]


def test_agent_and_knowledge_query_share_the_same_rag_answer(monkeypatch):
    from services.api.main import QueryRequest, execute_agent_run
    from services.api.routers import agent as agent_module
    from services.api.routers.common import knowledge_answer as knowledge_query_answer

    monkeypatch.setenv("IPX_ANSWER_MODE", "extractive")
    monkeypatch.setattr(agent_module, "get_chat_client", lambda: None)
    db, tenant, user, kb = _seed()
    try:
        question = "How do we deploy?"
        direct = knowledge_query_answer(db, tenant, kb, question, 5, user)
        run = asyncio.run(execute_agent_run(
            kb, QueryRequest(question=question), {"tenant": tenant, "sub": user}, db,
        ))

        assert run["status"] == "completed"
        assert run["mode"] == "orchestrated"
        assert run["answer"] == direct["answer"]
        assert _citations(run) == _citations(direct)
        assert _citations(run), "the seeded document should produce at least one citation"
    finally:
        db.close()


def test_without_a_knowledge_base_the_planner_never_sees_knowledge_tools(monkeypatch):
    from services.agent_runtime.orchestrator import Plan
    from services.api.main import QueryRequest, execute_agent_run
    from services.api.routers import agent as agent_module
    from services.harness_plugins import agent_native as native_module

    monkeypatch.setattr(agent_module, "get_chat_client", lambda: _FakeClient())
    db, tenant, user, _ = _seed()
    try:
        agent_id = str(db.execute(
            "SELECT id FROM agent_definitions WHERE tenant_id=? AND name='Knowledge Assistant'",
            (tenant,),
        ).fetchone()["id"])
        row = db.execute(
            "SELECT id FROM tool_definitions WHERE tenant_id=? AND name='workspace_list' AND version='1.0.0'",
            (tenant,),
        ).fetchone()
        if row is None:
            tool_id = str(uuid.uuid4())
            db.execute(
                "INSERT INTO tool_definitions(id,tenant_id,name,version,description,input_schema_json,transport,risk_level) "
                "VALUES(?,?,'workspace_list','1.0.0','List workspace files','{}','builtin','LOW')",
                (tool_id, tenant),
            )
        else:
            tool_id = str(row["id"])
        db.execute(
            "INSERT INTO agent_tool_bindings(id,tenant_id,agent_id,tool_id,enabled) VALUES(?,?,?,?,TRUE) "
            "ON CONFLICT DO NOTHING",
            (str(uuid.uuid4()), tenant, agent_id, tool_id),
        )
        db.commit()

        captured: dict = {}

        def fake_build_plan(question, tools, planner=None):
            captured["tools"] = [str(tool.get("name")) for tool in tools]
            return Plan(steps=[], question=question)

        # 计划工厂已随 ipx.agent.native 插件迁出，仍在这一层验证工具可见性。
        monkeypatch.setattr(native_module, "build_plan", fake_build_plan)
        run = asyncio.run(execute_agent_run(
            None, QueryRequest(question="hello"), {"tenant": tenant, "sub": user}, db,
        ))

        assert run["mode"] == "direct_answer"
        assert "knowledge_search" not in captured["tools"]
        assert "compare_versions" not in captured["tools"]
        assert "workspace_list" in captured["tools"]
    finally:
        db.close()
