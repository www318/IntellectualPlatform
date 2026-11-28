"""最小知识图谱：实体抽取、邻居查询与检索扩展。"""
from __future__ import annotations

import uuid

from services.api import database
from services.api import graph_index, graph_retrieval

TENANT = str(uuid.uuid4())
USER = str(uuid.uuid4())
KB = str(uuid.uuid4())
DOC_A = str(uuid.uuid4())
DOC_B = str(uuid.uuid4())


def _setup():
    database.initialize()
    root = database.connect()
    root.execute("INSERT INTO tenants(id,name,slug) VALUES(?, 'T', ?)", (TENANT, TENANT))
    root.execute(
        "INSERT INTO users(id,tenant_id,email,display_name,password_hash) VALUES(?,?,'graph@example.test','G','x')",
        (USER, TENANT),
    )
    root.commit()

    db = database.connect(TENANT)
    db.execute(
        "INSERT INTO knowledge_bases(id,tenant_id,name,created_by) VALUES(?,?,'KB',?)",
        (KB, TENANT, USER),
    )
    for document_id, filename, content in (
        (DOC_A, "handbook-a.md", "员工年假为每年十五天，置换政策适用本品。"),
        (DOC_B, "handbook-b.md", "员工年假申请需提前三个工作日，置换政策另见附件。"),
    ):
        db.execute(
            "INSERT INTO documents(id,tenant_id,knowledge_base_id,filename,media_type,object_key,"
            "version,status,content,checksum,created_by,chunk_count) "
            "VALUES(?,?,?,?,'text/markdown',?,'1','indexed',?,'',?,1)",
            (document_id, TENANT, KB, filename, f"key-{document_id}", content, USER),
        )
        db.execute(
            "INSERT INTO document_chunks(tenant_id,knowledge_base_id,document_id,version,chunk_index,"
            "text,start_offset,end_offset) VALUES(?,?,?,1,0,?,0,?)",
            (TENANT, KB, document_id, content, len(content)),
        )
    db.commit()
    return db


def test_entity_extraction_is_deduplicated_and_frequency_ordered(monkeypatch):
    names = graph_index.extract_entities("置换政策与年假，置换政策 RAGFlow ragflow")
    keys = [name.casefold() for name in names]
    assert len(keys) == len(set(keys))
    assert "置换" in names
    assert "政策" in names
    assert keys.count("ragflow") == 1
    # 高频词排在低频词之前（"置换"出现两次，"年假"一次）。
    assert keys.index("置换") < keys.index("年假")


def test_neighbours_share_entities_inside_the_same_knowledge_base(monkeypatch):
    monkeypatch.setenv("IPX_GRAPH_ENABLED", "true")
    db = _setup()
    graph_index.index_document_entities(db, TENANT, DOC_A, "员工年假为每年十五天，置换政策适用本品。")
    graph_index.index_document_entities(db, TENANT, DOC_B, "员工年假申请需提前三个工作日，置换政策另见附件。")

    neighbours = graph_retrieval.neighbor_document_ids(db, TENANT, KB, [DOC_A], limit=10)

    assert neighbours == [DOC_B]


def test_expansion_appends_neighbour_chunks_with_a_graph_marker(monkeypatch):
    monkeypatch.setenv("IPX_GRAPH_ENABLED", "true")
    db = _setup()
    graph_index.index_document_entities(db, TENANT, DOC_A, "员工年假为每年十五天，置换政策适用本品。")
    graph_index.index_document_entities(db, TENANT, DOC_B, "员工年假申请需提前三个工作日，置换政策另见附件。")
    monkeypatch.setenv("IPX_GRAPH_RETRIEVAL_ENABLED", "true")
    monkeypatch.setenv("IPX_GRAPH_EXPANSION_HITS", "2")
    base_hits = [{"document_id": DOC_A, "filename": "handbook-a.md", "version": 1, "chunk_index": 0, "text": "员工年假为每年十五天"}]

    expanded = graph_retrieval.expand_hits(db, TENANT, KB, "年假怎么申请", base_hits, limit=5)

    assert expanded[:1] == base_hits
    assert len(expanded) == 2
    graph_hit = expanded[1]
    assert graph_hit["document_id"] == DOC_B
    assert graph_hit["retrieval"]["graph"] is True
    assert graph_hit["score_breakdown"]["graph"] is True


def test_disabled_expansion_returns_the_original_hits(monkeypatch):
    monkeypatch.delenv("IPX_GRAPH_RETRIEVAL_ENABLED", raising=False)
    hits = [{"document_id": DOC_A, "version": 1, "chunk_index": 0, "text": "x"}]
    assert graph_retrieval.expand_hits(None, TENANT, KB, "q", hits, 5) is hits


def test_graph_indexing_is_idempotent(monkeypatch):
    db = _setup()
    monkeypatch.setenv("IPX_GRAPH_ENABLED", "true")
    content = "置换政策适用本品，置换政策另见附件。"

    first = graph_index.index_document_entities(db, TENANT, DOC_A, content)
    second = graph_index.index_document_entities(db, TENANT, DOC_A, content)

    assert first == second > 0
    assert db.execute("SELECT COUNT(*) AS c FROM document_entities WHERE document_id=?", (DOC_A,)).fetchone()["c"] == first
    assert db.execute("SELECT COUNT(*) AS c FROM entities").fetchone()["c"] == first


def test_graph_indexing_is_a_noop_when_disabled(monkeypatch):
    db = _setup()
    monkeypatch.delenv("IPX_GRAPH_ENABLED", raising=False)
    assert graph_index.index_document_entities(db, TENANT, DOC_A, "置换政策") == 0
    assert db.execute("SELECT COUNT(*) AS c FROM entities").fetchone()["c"] == 0
