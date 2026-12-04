"""Batch 2：删除传播的跨租户隔离——删 A 的记忆绝不动 B 的向量/候选/行。"""
from __future__ import annotations

import uuid
from datetime import UTC, datetime

import pytest
from testlib import register_account
from services.api import database, memory_governance


@pytest.fixture(autouse=True)
def _fresh_vector_store():
    # 向量命名空间是进程级单例；清空避免前序测试的向量点泄漏进断言。
    from services.api import memory_retrieval

    memory_retrieval.reset_memory_store()
    yield
    memory_retrieval.reset_memory_store()


def _seed_memory(tag: str):
    from services.agent_runtime.memory import store_memory

    account = register_account(f"DelIso Tenant {tag}")
    tenant_id, user_id = account["user"]["tenant_id"], account["user"]["id"]
    db = database.connect(tenant_id)
    memory_id = store_memory(
        db, tenant_id, user_id, f"{tag} 租户的长期记忆内容", kind="preference",
    )
    candidate_id = memory_governance.propose_memory_candidate(
        db, tenant_id, user_id, content=f"{tag} 租户的候选记忆", kind="user",
    )
    if candidate_id:
        db.execute(
            "UPDATE memory_candidates SET promoted_memory_id=? WHERE id=? AND tenant_id=?",
            (memory_id, candidate_id, tenant_id),
        )
    db.commit()
    return {"db": db, "tenant_id": tenant_id, "user_id": user_id,
            "memory_id": memory_id, "candidate_id": candidate_id}


def _vector_ids(tenant_id: str) -> set[str]:
    from services.api.memory_retrieval import get_memory_store

    return get_memory_store().all_point_ids(tenant_id)


def test_deleting_memory_of_one_tenant_spares_the_other():
    from services.agent_runtime.memory import propagate_memory_deletion

    entry_a, entry_b = _seed_memory("A"), _seed_memory("B")
    try:
        assert len(_vector_ids(entry_a["tenant_id"])) == 1
        assert len(_vector_ids(entry_b["tenant_id"])) == 1

        result = propagate_memory_deletion(entry_a["db"], entry_a["tenant_id"], entry_a["memory_id"])
        assert result["vectors_removed"] == 1

        # A 被清干净。
        assert _vector_ids(entry_a["tenant_id"]) == set()
        row_a = entry_a["db"].execute(
            "SELECT promoted_memory_id FROM memory_candidates WHERE id=?",
            (entry_a["candidate_id"],),
        ).fetchone()
        assert row_a is not None  # 行还在（审计），但状态已被归档
        status_a = entry_a["db"].execute(
            "SELECT status FROM memory_candidates WHERE id=?",
            (entry_a["candidate_id"],),
        ).fetchone()
        assert str(status_a["status"]) == "rejected"

        # B 一根毫毛不少：向量在、候选 pending、记忆行在。
        assert len(_vector_ids(entry_b["tenant_id"])) == 1
        status_b = entry_b["db"].execute(
            "SELECT status FROM memory_candidates WHERE id=? AND tenant_id=?",
            (entry_b["candidate_id"], entry_b["tenant_id"]),
        ).fetchone()
        assert str(status_b["status"]) == "pending"
        count_b = entry_b["db"].execute(
            "SELECT COUNT(*) AS n FROM agent_memories WHERE tenant_id=?",
            (entry_b["tenant_id"],),
        ).fetchone()
        assert int(count_b["n"]) == 1
    finally:
        entry_a["db"].close()
        entry_b["db"].close()


def test_vector_cleanup_cannot_delete_other_tenant_point():
    from services.api.memory_retrieval import remove_memory

    entry_a, entry_b = _seed_memory("A"), _seed_memory("B")
    try:
        # 攻击：A 的删除入口拿着 B 的 memory_id 调用 → 向量侧按租户过滤，删不掉。
        removed = remove_memory(entry_a["tenant_id"], entry_b["memory_id"])
        assert removed == 0
        assert len(_vector_ids(entry_b["tenant_id"])) == 1

        # B 的记忆行也未被触碰。
        row = entry_b["db"].execute(
            "SELECT id FROM agent_memories WHERE id=? AND tenant_id=?",
            (entry_b["memory_id"], entry_b["tenant_id"]),
        ).fetchone()
        assert row is not None
    finally:
        entry_a["db"].close()
        entry_b["db"].close()


def test_fact_deletion_candidate_rejection_is_tenant_scoped():
    account_a = register_account("DelIso Fact A")
    account_b = register_account("DelIso Fact B")
    candidates = {}
    for tag, account in (("A", account_a), ("B", account_b)):
        tenant_id = account["user"]["tenant_id"]
        db = database.connect(tenant_id)
        candidates[tag] = {
            "db": db,
            "tenant_id": tenant_id,
            "id": memory_governance.propose_fact_candidate(
                db, tenant_id, subject=f"{tag} 主体", predicate="OWNS", object_value="资产",
                valid_from=datetime(2025, 3, 1, tzinfo=UTC),
            ),
        }
    try:
        # A 拒掉 B 的候选 id → 什么都拒不到。
        with pytest.raises(LookupError):
            memory_governance.decide_fact_candidate(
                candidates["A"]["db"], candidates["A"]["tenant_id"],
                candidates["B"]["id"], approve=False,
            )
        for tag in ("A", "B"):
            row = candidates[tag]["db"].execute(
                "SELECT status FROM fact_candidates WHERE id=? AND tenant_id=?",
                (candidates[tag]["id"], candidates[tag]["tenant_id"]),
            ).fetchone()
            assert str(row["status"]) == "pending"
    finally:
        for entry in candidates.values():
            entry["db"].close()
