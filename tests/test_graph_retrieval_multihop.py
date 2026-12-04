"""KG-10 GraphRAG：受限多跳扩展、ACL 证据与局部社区摘要。"""
from __future__ import annotations

import uuid

import pytest

from services.api import database, graph_retrieval
from services.api.document_acl import replace_document_acl


@pytest.fixture()
def graph(monkeypatch):
    from packages.connector_hub.models import AclEntry

    monkeypatch.setenv("IPX_GRAPH_RETRIEVAL_ENABLED", "true")
    monkeypatch.setenv("IPX_GRAPH_RETRIEVAL_DEPTH", "2")
    monkeypatch.setenv("IPX_GRAPH_RAG_HITS", "5")

    database.initialize()
    tenant = str(uuid.uuid4())
    owner = str(uuid.uuid4())
    member = str(uuid.uuid4())
    other = str(uuid.uuid4())
    kb = str(uuid.uuid4())
    root = database.connect()
    root.execute("INSERT INTO tenants(id,name,slug) VALUES(?, 'T', ?)", (tenant, tenant))
    for user_id, label in ((owner, "Owner"), (member, "Member"), (other, "Other")):
        root.execute(
            "INSERT INTO users(id,tenant_id,email,display_name,password_hash) "
            "VALUES(?,?,?,?,'x')",
            (user_id, tenant, f"{label.lower()}-{user_id[:8]}@example.test", label),
        )
    root.commit()

    db = database.connect(tenant)
    db.execute(
        "INSERT INTO knowledge_bases(id,tenant_id,name,created_by) VALUES(?,?,'KB',?)",
        (kb, tenant, owner),
    )
    db.commit()

    documents: dict[str, str] = {}

    def document(filename: str, content: str) -> str:
        document_id = str(uuid.uuid4())
        db.execute(
            "INSERT INTO documents(id,tenant_id,knowledge_base_id,filename,media_type,object_key,"
            "version,status,content,checksum,created_by,chunk_count) "
            "VALUES(?,?,?,?,'text/markdown',?,'1','indexed',?,'',?,1)",
            (document_id, tenant, kb, filename, f"key-{document_id}", content, owner),
        )
        documents[filename] = document_id
        return document_id

    def entity(name: str) -> str:
        entity_id = str(uuid.uuid4())
        db.execute(
            "INSERT INTO entities(id,tenant_id,name,entity_type) VALUES(?,?,?,'term')",
            (entity_id, tenant, name),
        )
        return entity_id

    def mention(document_id: str, entity_id: str) -> None:
        db.execute(
            "INSERT INTO document_entities(tenant_id,document_id,entity_id,weight) "
            "VALUES(?,?,?,1.0)",
            (tenant, document_id, entity_id),
        )

    def relation(source: str, target: str, relation_type: str, document_id: str, excerpt: str) -> str:
        relation_id = str(uuid.uuid4())
        db.execute(
            "INSERT INTO entity_relations(id,tenant_id,source_entity_id,target_entity_id,"
            "relation,document_id,weight,confidence,status) "
            "VALUES(?,?,?,?,?,?,1.0,0.9,'ACTIVE')",
            (relation_id, tenant, source, target, relation_type, document_id),
        )
        db.execute(
            "INSERT INTO entity_relation_evidence(tenant_id,relation_id,document_id,excerpt,confidence) "
            "VALUES(?,?,?,?,0.9)",
            (tenant, relation_id, document_id, excerpt),
        )
        return relation_id

    doc_a = document("a.md", "张三负责 IPX 项目。")
    doc_b = document("b.md", "IPX 项目使用 PostgreSQL。")
    doc_c = document("c.md", "PostgreSQL 支撑 黑匣项目。")
    doc_d = document("d.md", "IPX 项目关联 秘密项目。")

    zhang = entity("张三")
    ipx = entity("IPX 项目")
    postgres = entity("PostgreSQL")
    blackbox = entity("黑匣项目")
    secret = entity("秘密项目")

    mention(doc_a, zhang)
    mention(doc_a, ipx)
    mention(doc_b, ipx)
    mention(doc_b, postgres)
    mention(doc_c, postgres)
    mention(doc_c, blackbox)
    mention(doc_d, ipx)
    mention(doc_d, secret)

    relation(zhang, ipx, "RESPONSIBLE_FOR", doc_a, "张三负责 IPX 项目")
    relation(ipx, postgres, "USES", doc_b, "IPX 项目使用 PostgreSQL")
    relation(postgres, blackbox, "DEPENDS_ON", doc_c, "PostgreSQL 支撑黑匣项目")
    relation(ipx, secret, "RELATED_TO", doc_d, "IPX 项目关联秘密项目")
    replace_document_acl(db, tenant, doc_d, [AclEntry("user", other)])
    db.commit()

    yield {
        "db": db, "tenant": tenant, "kb": kb, "owner": owner, "member": member,
        "other": other, "documents": documents,
        "doc_a": doc_a, "doc_b": doc_b, "doc_c": doc_c, "doc_d": doc_d,
    }
    db.close()


def _base_hit(document_id: str) -> dict:
    return {
        "document_id": document_id, "filename": "a.md", "version": 1,
        "chunk_index": 0, "text": "opening chunk",
    }


def test_multi_hop_expansion_adds_evidence_backed_hits(graph):
    db, tenant, kb = graph["db"], graph["tenant"], graph["kb"]
    hits = [_base_hit(graph["doc_a"])]

    expanded = graph_retrieval.expand_hits(
        db, tenant, kb, "张三负责什么", hits, limit=6, user_id=graph["member"],
    )

    assert expanded[0] is hits[0]
    added = expanded[1:]
    assert {hit["document_id"] for hit in added} >= {graph["doc_b"], graph["doc_c"]}
    second_hop = [hit for hit in added if hit["retrieval"]["hops"] == 2]
    assert second_hop and second_hop[0]["document_id"] == graph["doc_c"]
    graph_hit = next(hit for hit in added if hit["document_id"] == graph["doc_b"])
    assert graph_hit["graph_evidence"][0]["document_version"] == 1
    assert "--" in graph_hit["graph_context"]
    assert graph_hit["evidence_id"]


def test_multi_hop_expansion_never_returns_hidden_documents(graph):
    db, tenant, kb = graph["db"], graph["tenant"], graph["kb"]
    hits = [_base_hit(graph["doc_a"])]

    member = graph_retrieval.expand_hits(
        db, tenant, kb, "IPX 项目关联什么", hits, limit=6, user_id=graph["member"],
    )
    allowed = graph_retrieval.expand_hits(
        db, tenant, kb, "IPX 项目关联什么", hits, limit=6, user_id=graph["other"],
    )

    assert all(hit["document_id"] != graph["doc_d"] for hit in member)
    assert any(hit["document_id"] == graph["doc_d"] for hit in allowed)


def test_community_summary_only_counts_visible_evidence(graph):
    db, tenant, kb = graph["db"], graph["tenant"], graph["kb"]

    summary = graph_retrieval.community_summary(
        db, tenant, kb, "张三负责什么", user_id=graph["member"],
        document_ids=[graph["doc_a"]],
    )

    assert summary is not None
    assert summary["entity_count"] >= 4
    types = {item["type"] for item in summary["relation_types"]}
    assert {"RESPONSIBLE_FOR", "USES", "DEPENDS_ON"} <= types
    assert "RELATED_TO" not in types
    filenames = [item["filename"] for item in summary["evidence_sources"]]
    assert "d.md" not in filenames
    text = graph_retrieval.community_summary_text(summary)
    assert "局部社区摘要" in text and "RESPONSIBLE_FOR" in text


def test_answer_context_renders_graph_relation_line():
    from services.model_gateway.answer import _context

    hit = {
        "filename": "b.md", "version": 1, "chunk_index": 0,
        "text": "IPX 项目使用 PostgreSQL",
        "graph_context": "张三 --负责--> IPX 项目（第 1 跳）",
    }
    rendered = _context([hit])
    assert "图谱关系" in rendered
    assert "张三 --负责--> IPX 项目" in rendered
