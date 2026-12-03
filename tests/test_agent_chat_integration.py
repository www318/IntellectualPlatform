"""End-to-end Agent chat: profile assembly, RAG, events and run cleanup."""
from __future__ import annotations

import json
import uuid

from fastapi.testclient import TestClient

from conftest import register_account
from services.agent_runtime.orchestrator import Plan


def _auth(account: dict) -> dict:
    return {"Authorization": f"Bearer {account['access_token']}"}


class _SpyAssembly:
    """委托真实装配，只观察 Run 作用域是否被释放。"""

    def __init__(self, assembly, closed: list[bool]) -> None:
        self._assembly = assembly
        self._closed = closed

    def __getattr__(self, name):
        return getattr(self._assembly, name)

    async def close(self) -> None:
        self._closed.append(True)
        await self._assembly.close()


def _spy_assembly(monkeypatch) -> list[bool]:
    """记录真实聊天路由释放 Run 作用域的次数。"""
    from services.api.routers import agent as agent_router

    closed: list[bool] = []
    original = agent_router.assemble_run_plugins

    async def wrapper(*args, **kwargs):
        return _SpyAssembly(await original(*args, **kwargs), closed)

    monkeypatch.setattr(agent_router, "assemble_run_plugins", wrapper)
    return closed


def _insert_document(db, tenant_id: str, kb_id: str, user_id: str, content: str) -> None:
    db.execute(
        "INSERT INTO documents(id,tenant_id,knowledge_base_id,filename,media_type,content,byte_size,status,created_by) "
        "VALUES(?,?,?,'handbook.txt','text/plain',?,?,'indexed',?)",
        (str(uuid.uuid4()), tenant_id, kb_id, content, len(content), user_id),
    )
    db.commit()


def test_chat_api_wires_profile_rag_events_and_releases_the_run_scope(monkeypatch):
    from services.api import database
    from services.api.main import app

    account = register_account("Chat Integration Tenant")
    tenant_id = account["user"]["tenant_id"]
    closed = _spy_assembly(monkeypatch)
    headers = _auth(account)
    db = database.connect(tenant_id)
    try:
        with TestClient(app) as client:
            kb = client.post("/api/knowledge-bases", headers=headers, json={"name": "Handbook"})
            assert kb.status_code == 201, kb.text
            kb_id = kb.json()["id"]
            _insert_document(
                db, tenant_id, kb_id, account["user"]["id"],
                "员工年假政策：每位员工每年可休 20 天带薪年假。",
            )
            resp = client.post(
                f"/api/knowledge-bases/{kb_id}/agent",
                headers=headers,
                json={"question": "请只调用 knowledge_search 查询：年假有多少天？", "limit": 5},
            )
            assert resp.status_code == 200, resp.text
            body = resp.json()
            assert body["status"] == "completed"
            assert body["citations"], body
            assert "20" in body["answer"] or "年假" in body["answer"]

            events = db.execute(
                "SELECT event_type FROM run_events WHERE tenant_id=? AND run_id=?",
                (tenant_id, body["run_id"]),
            ).fetchall()
            types = {str(row["event_type"]) for row in events}
            assert "execution.run.started" in types
            assert "execution.planner.selected" in types
            assert "execution.step.succeeded" in types
            assert "execution.answer.ready" in types

            planner = db.execute(
                "SELECT payload FROM run_events WHERE tenant_id=? AND run_id=? "
                "AND event_type='execution.planner.selected' ORDER BY sequence DESC LIMIT 1",
                (tenant_id, body["run_id"]),
            ).fetchone()
            payload = planner["payload"]
            payload = payload if isinstance(payload, dict) else json.loads(payload or "{}")
            assert "degraded" in payload

            # 生产主链路注入的是带审计观察者的注册表，而不是空 HookRegistry。
            hook_rows = db.execute(
                "SELECT action FROM audit_logs WHERE tenant_id=? AND resource_type='harness_hook'",
                (tenant_id,),
            ).fetchall()
            actions = {str(row["action"]) for row in hook_rows}
            assert "harness.tool.before_execute" in actions
            assert "harness.tool.after_execute" in actions
    finally:
        db.close()

    assert closed == [True]


def test_chat_api_releases_the_scope_when_planning_raises(monkeypatch):
    from services.api.main import app
    from services.harness_plugins import agent_native

    account = register_account("Chat Planner Failure Tenant")
    closed = _spy_assembly(monkeypatch)

    def boom(self, request, engine):
        raise RuntimeError("planner exploded")

    monkeypatch.setattr(agent_native.NativeAgent, "plan", boom)
    with TestClient(app, raise_server_exceptions=False) as client:
        resp = client.post(
            "/api/agent/chat",
            headers=_auth(account),
            json={"question": "你好"},
        )
        assert resp.status_code == 500, resp.text
    assert closed == [True]


def test_chat_api_releases_the_scope_when_direct_answer_persistence_raises(monkeypatch):
    from services.api.main import app
    from services.api.routers import agent as agent_router

    class _Reply:
        text = "你好！我是 IPX Agent。"
        model = "fake-model"
        prompt_tokens = 3
        completion_tokens = 4
        latency_ms = 5
        reasoning = ""

    class _Client:
        model = "fake-model"

        def complete(self, messages, **kwargs):
            return _Reply()

    account = register_account("Chat Direct Failure Tenant")
    closed = _spy_assembly(monkeypatch)
    monkeypatch.setattr(agent_router, "get_chat_client", lambda: _Client())

    def fail_audit(*args, **kwargs):
        raise RuntimeError("audit store unavailable")

    monkeypatch.setattr(agent_router, "audit", fail_audit)
    with TestClient(app, raise_server_exceptions=False) as client:
        resp = client.post(
            "/api/agent/chat",
            headers=_auth(account),
            json={"question": "你好"},
        )
        assert resp.status_code == 500, resp.text
    assert closed == [True]


def test_knowledge_failure_does_not_become_a_generic_answer(monkeypatch):
    from services.api import database
    from services.api.main import app
    from services.harness_plugins import agent_native, rag_knowledge

    account = register_account("Chat Knowledge Failure Tenant")
    tenant_id = account["user"]["tenant_id"]
    headers = _auth(account)
    db = database.connect(tenant_id)
    try:
        with TestClient(app) as client:
            kb = client.post("/api/knowledge-bases", headers=headers, json={"name": "Handbook"})
            assert kb.status_code == 201, kb.text
            kb_id = kb.json()["id"]

            # 让规划器零步骤进入“知识库直答”分支，再让检索失败。
            monkeypatch.setattr(
                agent_native, "build_plan",
                lambda question, tools, planner=None, **kwargs: Plan(steps=[], question=question),
            )

            def fail_answer(self, question, limit, **kwargs):
                raise RuntimeError("vector store unavailable")

            monkeypatch.setattr(rag_knowledge.KnowledgeRag, "answer", fail_answer)
            resp = client.post(
                f"/api/knowledge-bases/{kb_id}/agent",
                headers=headers,
                json={"question": "年假有多少天？"},
            )
            assert resp.status_code == 200, resp.text
            body = resp.json()
            assert body["mode"] == "knowledge_unavailable"
            assert "知识库检索暂时不可用" in body["answer"]
            assert body["citations"] == []

            rows = db.execute(
                "SELECT payload FROM run_events WHERE tenant_id=? AND run_id=? "
                "AND event_type='execution.knowledge.failed'",
                (tenant_id, body["run_id"]),
            ).fetchall()
            assert len(rows) == 1
            payload = rows[0]["payload"]
            payload = payload if isinstance(payload, dict) else json.loads(payload or "{}")
            assert payload["stage"] == "retrieval"
            assert payload["error"] == "RuntimeError"
    finally:
        db.close()


def test_hook_audit_sql_failure_does_not_abort_the_run():
    from services.api import database
    from services.api.main import app

    account = register_account("Chat Hook Audit Failure Tenant")
    tenant_id = account["user"]["tenant_id"]
    headers = _auth(account)
    db = database.connect(tenant_id)
    try:
        # 只让 harness_hook 的审计写入在 SQL 层失败，模拟事务中止。
        db.execute(
            "CREATE OR REPLACE FUNCTION ipx_test_fail_hook_audit() RETURNS trigger AS $$ "
            "BEGIN IF NEW.resource_type = 'harness_hook' THEN "
            "RAISE EXCEPTION 'hook audit unavailable'; END IF; RETURN NEW; END; "
            "$$ LANGUAGE plpgsql"
        )
        db.execute("DROP TRIGGER IF EXISTS ipx_test_fail_hook_audit ON audit_logs")
        db.execute(
            "CREATE TRIGGER ipx_test_fail_hook_audit BEFORE INSERT ON audit_logs "
            "FOR EACH ROW EXECUTE FUNCTION ipx_test_fail_hook_audit()"
        )
        db.commit()
        try:
            with TestClient(app) as client:
                kb = client.post("/api/knowledge-bases", headers=headers, json={"name": "Handbook"})
                assert kb.status_code == 201, kb.text
                kb_id = kb.json()["id"]
                _insert_document(
                    db, tenant_id, kb_id, account["user"]["id"],
                    "员工年假政策：每位员工每年可休 20 天带薪年假。",
                )
                resp = client.post(
                    f"/api/knowledge-bases/{kb_id}/agent",
                    headers=headers,
                    json={"question": "请只调用 knowledge_search 查询：年假有多少天？", "limit": 5},
                )
                assert resp.status_code == 200, resp.text
                body = resp.json()
                assert body["status"] == "completed"
                assert body["citations"], body

                types = {
                    str(row["event_type"]) for row in db.execute(
                        "SELECT event_type FROM run_events WHERE tenant_id=? AND run_id=?",
                        (tenant_id, body["run_id"]),
                    ).fetchall()
                }
                assert "execution.step.succeeded" in types
                hooks = db.execute(
                    "SELECT count(*) AS n FROM audit_logs "
                    "WHERE tenant_id=? AND resource_type='harness_hook'",
                    (tenant_id,),
                ).fetchone()
                assert hooks["n"] == 0
        finally:
            db.execute("DROP TRIGGER IF EXISTS ipx_test_fail_hook_audit ON audit_logs")
            db.execute("DROP FUNCTION IF EXISTS ipx_test_fail_hook_audit()")
            db.commit()
    finally:
        db.close()
