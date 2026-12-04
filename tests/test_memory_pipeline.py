"""IPX Context Engine Phase 5：outbox 抽取管道、Episode 接入、会话摘要与删除传播。"""
from __future__ import annotations

import uuid
from datetime import UTC, datetime

import pytest

from services.api import database, memory_governance
from services.agent_runtime import memory as memory_service


@pytest.fixture(autouse=True)
def _fresh_vector_store():
    # 向量命名空间是进程级单例；清空避免前序测试的向量点泄漏进断言。
    from services.api import memory_retrieval

    memory_retrieval.reset_memory_store()
    yield
    memory_retrieval.reset_memory_store()


@pytest.fixture()
def tenant():
    from conftest import register_account

    account = register_account("Pipeline Tenant")
    tenant_id = account["user"]["tenant_id"]
    user_id = account["user"]["id"]
    db = database.connect(tenant_id)
    conversation_id = str(uuid.uuid4())
    db.execute(
        "INSERT INTO agent_conversations(id,tenant_id,user_id,title) VALUES(?,?,?,'T')",
        (conversation_id, tenant_id, user_id),
    )
    db.commit()
    yield account, db, conversation_id
    db.close()


def _message(db, tenant_id: str, user_id: str, conversation_id: str,
             run_id: str, role: str, content: str, seq: int) -> None:
    # agent_messages.run_id 有外键指向 agent_runs，先补一条最小 run。
    db.execute(
        "INSERT INTO agent_runs(id,tenant_id,user_id,question,status,answer) "
        "VALUES(?,?,?,'记忆管道测试','running','') ON CONFLICT (id) DO NOTHING",
        (run_id, tenant_id, user_id),
    )
    db.execute(
        "INSERT INTO agent_messages(id,tenant_id,conversation_id,run_id,role,content,sequence_no) "
        "VALUES(?,?,?,?,?,?,?)",
        (str(uuid.uuid4()), tenant_id, conversation_id, run_id, role, content, seq),
    )


def test_extraction_job_round_trips_through_outbox(tenant):
    account, db, conversation_id = tenant
    tenant_id, user_id = account["user"]["tenant_id"], account["user"]["id"]
    run_id = str(uuid.uuid4())

    assert memory_governance.enqueue_extraction_job(
        tenant_id, run_id, user_id=user_id,
        conversation_id=conversation_id, db=db,
    )
    db.commit()
    jobs = memory_governance.pending_extraction_jobs(db, tenant_id)
    assert len(jobs) == 1
    assert jobs[0]["payload"]["run_id"] == run_id
    assert jobs[0]["payload"]["user_id"] == user_id

    # worker 消费端：信封 → 抽取任务（幂等，重复消费不产生重复行）
    from services.ingestion_worker.memory_jobs import handle_memory_event

    envelope = {"id": "evt-1", "type": memory_governance.EXTRACTION_EVENT_TYPE, "data": jobs[0]["payload"]}
    assert handle_memory_event(envelope) == 0  # 无 LLM 客户端：只跑 Episode 规则通道
    assert handle_memory_event(envelope) == 0


def test_run_episode_ingestion_proposes_fact_candidates(tenant):
    account, db, conversation_id = tenant
    tenant_id, user_id = account["user"]["tenant_id"], account["user"]["id"]
    run_id = str(uuid.uuid4())
    _message(db, tenant_id, user_id, conversation_id, run_id, "user", "张三负责 IPX 项目，自 2025 年 1 月起。", 1)
    _message(db, tenant_id, user_id, conversation_id, run_id, "assistant", "好的，已记录李四负责采购。", 2)
    db.commit()

    proposed = memory_service.extract_run_memories(
        db, tenant_id, user_id, None, conversation_id, run_id, None,
    )
    assert proposed == 0  # 无 LLM 不产生记忆

    candidates = memory_governance.list_fact_candidates(db, tenant_id, status="pending")
    # 只取用户轮次：助手说的"李四负责采购"不进候选
    assert len(candidates) == 1
    assert candidates[0]["subject"] == "张三"
    assert candidates[0]["source_run_id"] == run_id
    assert candidates[0]["source_conversation_id"] == conversation_id

    # 幂等：同一 run 重复抽取不重复登记
    memory_service.extract_run_memories(
        db, tenant_id, user_id, None, conversation_id, run_id, None,
    )
    assert len(memory_governance.list_fact_candidates(db, tenant_id, status="pending")) == 1


class _StubClient:
    model = "stub-model"

    def complete(self, messages, **kwargs):
        class _Result:
            text = "本次对话确定了发布流程需要双人审批。"
            model = "stub-model"
            prompt_tokens = 1
            completion_tokens = 1
            cached_input_tokens = 0
            reasoning_tokens = 0
            latency_ms = 1

        return _Result()


def test_summarize_conversation_is_idempotent_and_queryable(tenant):
    account, db, conversation_id = tenant
    tenant_id, user_id = account["user"]["tenant_id"], account["user"]["id"]
    _message(db, tenant_id, user_id, conversation_id, str(uuid.uuid4()), "user", "我们定一下发布流程。", 1)
    _message(db, tenant_id, user_id, conversation_id, str(uuid.uuid4()), "assistant", "建议双人审批。", 2)
    db.commit()

    first = memory_service.summarize_conversation(
        db, tenant_id, conversation_id, _StubClient(), created_by=user_id,
    )
    assert first and "双人审批" in first["summary"]
    second = memory_service.summarize_conversation(
        db, tenant_id, conversation_id, _StubClient(), created_by=user_id,
    )
    assert second["id"] == first["id"]  # 同一内容幂等，不落新行

    latest = memory_service.latest_summary(db, tenant_id, conversation_id)
    assert latest and latest["id"] == first["id"]
    count = db.execute(
        "SELECT count(*) AS c FROM conversation_summaries WHERE tenant_id=?",
        (tenant_id,),
    ).fetchone()["c"]
    assert count == 1


def test_propagate_memory_deletion_cleans_vectors_and_candidates(tenant):
    account, db, _ = tenant
    tenant_id, user_id = account["user"]["tenant_id"], account["user"]["id"]

    candidate_id = memory_governance.propose_memory_candidate(
        db, tenant_id, user_id, content="发布流程需要双人审批", kind="project",
    )
    db.commit()
    memory_id = memory_service.store_memory(db, tenant_id, user_id, "发布流程需要双人审批并留存记录")
    db.commit()
    # 候选晋升指向该记忆后又删除：pending 候选一并归档
    db.execute(
        "UPDATE memory_candidates SET promoted_memory_id=? WHERE id=?",
        (memory_id, candidate_id),
    )
    db.commit()
    from services.api.memory_retrieval import get_memory_store

    assert len(get_memory_store().points) == 1

    result = memory_service.propagate_memory_deletion(db, tenant_id, memory_id)
    db.commit()
    assert result["vectors_removed"] == 1
    assert result["candidates_archived"] == 1
    assert len(get_memory_store().points) == 0
    row = db.execute(
        "SELECT status FROM memory_candidates WHERE id=?", (candidate_id,),
    ).fetchone()
    assert str(row["status"]) == "rejected"


def test_schedule_run_extraction_enqueues_outbox_row(tenant):
    import asyncio

    account, db, conversation_id = tenant
    tenant_id, user_id = account["user"]["tenant_id"], account["user"]["id"]
    run_id = str(uuid.uuid4())

    asyncio.run(_schedule(tenant_id, user_id, conversation_id, run_id, db))
    db.commit()
    jobs = memory_governance.pending_extraction_jobs(db, tenant_id)
    assert [job["payload"]["run_id"] for job in jobs] == [run_id]


async def _schedule(tenant_id: str, user_id: str, conversation_id: str, run_id: str, db) -> None:
    memory_service.schedule_run_extraction(
        tenant_id, user_id, None, conversation_id, run_id, db=db,
    )
    # 让进程内任务先跑完，避免测试结束时还有悬挂任务
    import asyncio as _asyncio

    tasks = list(memory_service._BACKGROUND_TASKS)
    if tasks:
        await _asyncio.gather(*tasks, return_exceptions=True)
