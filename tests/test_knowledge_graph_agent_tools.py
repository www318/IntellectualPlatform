"""KG-12 Agent 图谱工具：目录、绑定、ACL 与 GraphRAG 检索。"""
from __future__ import annotations

import uuid

import pytest
from fastapi.testclient import TestClient

from conftest import register_account
from services.api import database
from services.api.document_acl import replace_document_acl
from services.api.main import app
from services.knowledge_graph.tools import KG_TOOL_NAMES, run_tool


@pytest.fixture()
def graph():
    from packages.connector_hub.models import AclEntry

    account = register_account("KG Agent Tools")
    tenant_id = account["user"]["tenant_id"]
    owner = account["user"]["id"]
    member = str(uuid.uuid4())
    other = str(uuid.uuid4())
    db = database.connect(tenant_id)
    for user_id, label in ((member, "Member"), (other, "Other")):
        db.execute(
            "INSERT INTO users(id,tenant_id,email,display_name,password_hash) "
            "VALUES(?,?,?,?,'h')",
            (user_id, tenant_id, f"{label.lower()}-{user_id[:8]}@example.test", label),
        )
    kb_id = str(uuid.uuid4())
    db.execute(
        "INSERT INTO knowledge_bases(id,tenant_id,name,created_by) VALUES(?,?,'KB',?)",
        (kb_id, tenant_id, owner),
    )
    db.commit()

    def document(filename: str, content: str) -> str:
        document_id = str(uuid.uuid4())
        db.execute(
            "INSERT INTO documents(id,tenant_id,knowledge_base_id,filename,media_type,object_key,"
            "version,status,content,checksum,created_by,chunk_count) "
            "VALUES(?,?,?,?,'text/markdown',?,'1','indexed',?,'',?,1)",
            (document_id, tenant_id, kb_id, filename, f"key-{document_id}", content, owner),
        )
        return document_id

    def entity(name: str) -> str:
        entity_id = str(uuid.uuid4())
        db.execute(
            "INSERT INTO entities(id,tenant_id,name,entity_type) VALUES(?,?,?,'term')",
            (entity_id, tenant_id, name),
        )
        return entity_id

    def mention(document_id: str, entity_id: str) -> None:
        db.execute(
            "INSERT INTO document_entities(tenant_id,document_id,entity_id,weight) VALUES(?,?,?,1.0)",
            (tenant_id, document_id, entity_id),
        )

    def relation(source: str, target: str, kind: str, document_id: str, excerpt: str) -> tuple[str, str]:
        relation_id, evidence_id = str(uuid.uuid4()), str(uuid.uuid4())
        db.execute(
            "INSERT INTO entity_relations(id,tenant_id,source_entity_id,target_entity_id,"
            "relation,document_id,weight,confidence,status) "
            "VALUES(?,?,?,?,?,?,1.0,0.9,'ACTIVE')",
            (relation_id, tenant_id, source, target, kind, document_id),
        )
        db.execute(
            "INSERT INTO entity_relation_evidence(id,tenant_id,relation_id,document_id,excerpt,confidence) "
            "VALUES(?,?,?,?,?,0.9)",
            (evidence_id, tenant_id, relation_id, document_id, excerpt),
        )
        return relation_id, evidence_id

    doc_a = document("a.md", "张三负责 IPX 项目。")
    doc_b = document("b.md", "IPX 项目使用 PostgreSQL。")
    doc_c = document("c.md", "IPX 项目关联 黑匣项目。")

    zhang = entity("张三")
    ipx = entity("IPX 项目")
    postgres = entity("PostgreSQL")
    blackbox = entity("黑匣项目")
    for doc, node in ((doc_a, zhang), (doc_a, ipx), (doc_b, ipx), (doc_b, postgres), (doc_c, ipx), (doc_c, blackbox)):
        mention(doc, node)

    relation(zhang, ipx, "RESPONSIBLE_FOR", doc_a, "张三负责 IPX 项目")
    relation(ipx, postgres, "USES", doc_b, "IPX 项目使用 PostgreSQL")
    _, hidden_evidence = relation(ipx, blackbox, "RELATED_TO", doc_c, "IPX 项目关联黑匣项目")
    replace_document_acl(db, tenant_id, doc_c, [AclEntry("user", other)])
    db.commit()
    yield {
        "db": db, "tenant_id": tenant_id, "owner": owner, "member": member,
        "other": other, "kb_id": kb_id, "documents": {
            "a": doc_a, "b": doc_b, "c": doc_c,
        },
        "entities": {"zhang": zhang, "ipx": ipx, "postgres": postgres, "blackbox": blackbox},
        "hidden_evidence": hidden_evidence,
        "headers": {"Authorization": f"Bearer {account['access_token']}"},
    }
    db.close()


def test_agent_tool_catalog_and_seed_bindings(graph):
    db, tenant_id = graph["db"], graph["tenant_id"]
    with TestClient(app) as client:
        catalog = client.get("/api/agent/tools", headers=graph["headers"])
        assert catalog.status_code == 200, catalog.text
        names = {tool["name"] for tool in catalog.json()["tools"]}
        assert KG_TOOL_NAMES <= names

    definitions = db.execute(
        "SELECT COUNT(*) AS count FROM tool_definitions WHERE tenant_id=? AND name LIKE 'kg\\_%'",
        (tenant_id,),
    ).fetchone()
    assert int(definitions["count"]) == len(KG_TOOL_NAMES)
    bindings = db.execute(
        "SELECT COUNT(*) AS count FROM agent_tool_bindings b "
        "JOIN tool_definitions t ON t.id=b.tool_id AND t.tenant_id=b.tenant_id "
        "WHERE b.tenant_id=? AND t.name LIKE 'kg\\_%' AND b.enabled=TRUE",
        (tenant_id,),
    ).fetchone()
    assert int(bindings["count"]) == len(KG_TOOL_NAMES)


def test_agent_tools_follow_entity_acl_not_admin(graph):
    db, tenant_id = graph["db"], graph["tenant_id"]
    member, owner, other = graph["member"], graph["owner"], graph["other"]
    blackbox = graph["entities"]["blackbox"]

    member_hit = run_tool(
        "kg_get_entity", {"entity_id": blackbox},
        db=db, tenant_id=tenant_id, user_id=member,
    )
    assert member_hit == {"found": False, "entity": None}

    # 租户管理员通过 Agent 工具也不获得旁路：文档 ACL 仍然生效。
    owner_hit = run_tool(
        "kg_get_entity", {"entity_id": blackbox},
        db=db, tenant_id=tenant_id, user_id=owner,
    )
    assert owner_hit["found"] is False

    other_hit = run_tool(
        "kg_get_entity", {"entity_id": blackbox},
        db=db, tenant_id=tenant_id, user_id=other,
    )
    assert other_hit["found"] is True
    assert other_hit["entity"]["name"] == "黑匣项目"


def test_agent_search_neighbors_relationships_and_paths(graph):
    db, tenant_id = graph["db"], graph["tenant_id"]
    member = graph["member"]
    ipx = graph["entities"]["ipx"]
    zhang = graph["entities"]["zhang"]
    postgres = graph["entities"]["postgres"]

    found = run_tool(
        "kg_search_entities", {"query": "项目"},
        db=db, tenant_id=tenant_id, user_id=member,
    )
    assert {item["name"] for item in found["items"]} == {"IPX 项目"}

    neighbors = run_tool(
        "kg_get_neighbors", {"entity_id": ipx},
        db=db, tenant_id=tenant_id, user_id=member,
    )
    labels = {item["node"]["label"] for item in neighbors["neighbors"]["items"]}
    assert labels == {"张三", "PostgreSQL"}

    relationships = run_tool(
        "kg_query_relationships", {"entity_id": ipx},
        db=db, tenant_id=tenant_id, user_id=member,
    )
    assert {item["relationship"]["type"] for item in relationships["items"]} == {
        "RESPONSIBLE_FOR", "USES",
    }
    assert all(item["evidence_count"] == 1 for item in relationships["items"])

    paths = run_tool(
        "kg_find_paths", {"from_entity_id": zhang, "to_entity_id": postgres},
        db=db, tenant_id=tenant_id, user_id=member,
    )
    assert paths["found"] is True
    assert paths["paths"]["paths"][0]["length"] == 2
    assert [node["label"] for node in paths["paths"]["paths"][0]["nodes"]] == [
        "张三", "IPX 项目", "PostgreSQL",
    ]


def test_real_agent_run_invokes_kg_tool(graph, monkeypatch):
    """真实 execute_agent_run：规划器选择 kg_search_entities 并得到工具结果。"""
    import asyncio
    import json

    from services.api import main as api_main
    from services.api.main import QueryRequest
    from services.model_gateway.client import ChatResult

    class ScriptedClient:
        model = "scripted"

        def __init__(self):
            self.calls = 0

        def complete(self, messages, **kwargs):
            self.calls += 1
            if "可用工具" in messages[-1]["content"]:
                return ChatResult(
                    text=json.dumps({
                        "steps": [{
                            "step_id": "kg1", "tool": "kg_search_entities",
                            "arguments": {"query": "IPX"}, "depends_on": [],
                        }],
                    }),
                    model=self.model, prompt_tokens=12, completion_tokens=8, latency_ms=1,
                )
            return ChatResult(
                text="IPX 项目在可见图谱中由张三负责。",
                model=self.model, prompt_tokens=12, completion_tokens=8, latency_ms=1,
            )

    client = ScriptedClient()
    monkeypatch.setattr("services.api.routers.agent.get_chat_client", lambda: client)
    monkeypatch.setenv("IPX_PLANNER_MODE", "auto")

    result = asyncio.run(api_main.execute_agent_run(
        graph["kb_id"], QueryRequest(question="IPX 项目由谁负责？"),
        {"tenant": graph["tenant_id"], "sub": graph["owner"]}, graph["db"],
    ))

    tools = [step.get("tool") for step in result.get("steps", [])]
    assert "kg_search_entities" in tools
    assert result["answer"]


def test_agent_evidence_and_graph_retrieve(graph, monkeypatch):
    db, tenant_id, kb_id = graph["db"], graph["tenant_id"], graph["kb_id"]
    member = graph["member"]

    hidden = run_tool(
        "kg_get_evidence", {"evidence_id": graph["hidden_evidence"]},
        db=db, tenant_id=tenant_id, user_id=member,
    )
    assert hidden == {"found": False, "evidence": None}

    captured: dict = {}

    def fake_retrieve(db, tenant, kb, query, limit=5, *, user_id=None, **kwargs):
        captured.update({"tenant": tenant, "kb": kb, "query": query, "user_id": user_id})
        return [{
            "document_id": graph["documents"]["b"], "filename": "b.md", "version": 1,
            "chunk_index": 0, "text": "IPX 项目使用 PostgreSQL", "score": 0.8,
            "graph_context": "张三 --负责--> IPX 项目（第 1 跳）",
            "graph_evidence": [{"relationship_id": "r", "evidence_id": "e"}],
        }]

    monkeypatch.setattr("services.api.hybrid_retrieval.retrieve", fake_retrieve)
    result = run_tool(
        "kg_graph_retrieve", {"query": "IPX 依赖什么技术"},
        db=db, tenant_id=tenant_id, user_id=member, knowledge_base_id=kb_id,
    )
    assert captured == {
        "tenant": tenant_id, "kb": kb_id, "query": "IPX 依赖什么技术", "user_id": member,
    }
    assert result["passages"][0]["filename"] == "b.md"
    assert result["passages"][0]["graph_evidence"][0]["evidence_id"] == "e"
    assert "community_summary" in result

    with pytest.raises(ValueError):
        run_tool(
            "kg_graph_retrieve", {"query": "x"},
            db=db, tenant_id=tenant_id, user_id=member,
        )
    with pytest.raises(ValueError):
        run_tool("kg_get_entity", {"entity_id": "not-a-uuid"},
                 db=db, tenant_id=tenant_id, user_id=member)
    with pytest.raises(ValueError):
        run_tool("unknown_tool", {}, db=db, tenant_id=tenant_id, user_id=member)
