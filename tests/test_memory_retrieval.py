"""IPX Context Engine Phase 4：记忆混合检索、向量命名空间与事实行语义选择。"""
from __future__ import annotations

from datetime import UTC, datetime

import pytest

from services.api import memory_retrieval


@pytest.fixture(autouse=True)
def _fresh_store():
    memory_retrieval.reset_memory_store()
    yield
    memory_retrieval.reset_memory_store()


def _memories() -> list[dict]:
    return [
        {"id": "m-style", "kind": "preference", "content": "代码评审时优先给出结论再展开理由",
         "confidence": 0.9, "created_at": datetime.now(UTC)},
        {"id": "m-db", "kind": "project", "content": "CRM 系统使用 PostgreSQL 16",
         "confidence": 0.6, "created_at": datetime.now(UTC)},
        {"id": "m-py", "kind": "user", "content": "写 Python 时类型注解必须齐全",
         "confidence": 0.85, "created_at": datetime.now(UTC)},
        {"id": "m-voice", "kind": "feedback", "content": "回答引用原文时标注页码",
         "confidence": 0.9, "created_at": datetime.now(UTC)},
    ]


def test_hybrid_rank_prefers_task_relevant_memories():
    ranked = memory_retrieval.hybrid_rank_memories(
        _memories(), "帮我 review 这段 Python 代码的风格", limit=3,
    )
    ids = [item["id"] for item in ranked]
    assert "m-py" in ids and "m-style" in ids
    top = ranked[0]
    assert top["selection"]["reason"] in {"hybrid", "pinned_kind"}
    assert "score" in top["selection"] and "retrieval" in top["selection"]


def test_hybrid_rank_keeps_stable_kind_on_unrelated_query():
    memories = [
        {"id": "m-math", "kind": "project", "content": "发布流程需要双人审批",
         "confidence": 0.6, "created_at": datetime.now(UTC)},
        {"id": "m-lang", "kind": "user", "content": "所有输出使用简体中文",
         "confidence": 0.95, "created_at": datetime.now(UTC)},
    ]
    ranked = memory_retrieval.hybrid_rank_memories(memories, "1+1 等于几", limit=2)
    ids = [item["id"] for item in ranked]
    # 无关查询：project 不注入，常驻 user kind 钉选保留
    assert "m-math" not in ids
    assert ids == ["m-lang"]
    assert ranked[0]["selection"]["reason"] == "pinned_kind"


def test_hybrid_rank_without_query_returns_input_order():
    memories = _memories()
    ranked = memory_retrieval.hybrid_rank_memories(memories, "  ", limit=2)
    assert [item["id"] for item in ranked] == ["m-style", "m-db"]


def test_memory_vector_index_round_trip_and_delete_propagation():
    import uuid

    # 租户合同收紧（Batch 3）：检索/索引入口经 tenant_of 校验 UUID。
    tenant = str(uuid.uuid4())
    memory_retrieval.index_memory(tenant, "mem-1", "记住：发布需要双人审批", kind="user")
    memory_retrieval.index_memory(tenant, "mem-2", "回答引用原文", kind="feedback")
    store = memory_retrieval.get_memory_store()
    assert len(store.points) == 2

    removed = memory_retrieval.remove_memory(tenant, "mem-1")
    assert removed == 1
    assert len(store.points) == 1
    assert memory_retrieval.remove_memory(tenant, "missing") == 0


def test_select_lines_ranks_relevant_fact_lines_first():
    lines = [
        "张三 负责 IPX 项目（2025-01-01 起；来源 a.md）",
        "李四 担任 技术总监（2025-01-01 起；来源 b.md）",
        "王五 负责 采购（2025-01-01 起；来源 c.md）",
    ]
    selected = memory_retrieval.select_lines(lines, "谁负责 IPX 项目？", limit=1)
    assert selected == ["张三 负责 IPX 项目（2025-01-01 起；来源 a.md）"]
    # 行数不超过 limit 时原样返回
    assert memory_retrieval.select_lines(lines, "x", limit=5) == lines


def test_memory_retrieval_mode_env_switch(monkeypatch):
    monkeypatch.setenv("IPX_MEMORY_RETRIEVAL", "terms")
    assert memory_retrieval.memory_retrieval_mode() == "terms"
    monkeypatch.delenv("IPX_MEMORY_RETRIEVAL")
    assert memory_retrieval.memory_retrieval_mode() == "hybrid"
