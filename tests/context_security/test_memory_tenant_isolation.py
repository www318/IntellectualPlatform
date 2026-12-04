"""Batch 1：记忆域数据的跨租户隔离（PostgreSQL RLS + 查询租户过滤）。

攻击面：持有租户 A 连接的调用方，试图读到租户 B 的 facts / summaries /
memories。防线：FORCE RLS（即使 SQL 忘写 tenant_id 过滤也拿不到他租户行）
与服务层查询的租户参数。
"""
from __future__ import annotations

import uuid
from datetime import UTC, datetime

from testlib import register_account, runtime_connection
from services.api import database, memory_governance


def _runtime_rows(tenant_id: str, sql: str) -> list:
    """以非超级用户运行时角色（ipx_app）执行裸查询——真正受 RLS 约束的主体。

    测试套件默认以库属主连接（超级用户旁路 RLS 便于布置数据），所以
    「忘写 tenant_id 过滤」的防线必须切到运行时角色来验证。
    """
    with runtime_connection() as runtime:
        runtime.execute("SELECT set_config('app.tenant_id', %s::text, false)", (str(tenant_id),))
        runtime.commit()
        cursor = runtime.execute(sql)
        columns = [description.name for description in cursor.description]
        return [dict(zip(columns, row)) for row in cursor.fetchall()]


def _seed_tenants():
    accounts = {}
    for tag in ("A", "B"):
        account = register_account(f"MemIso Tenant {tag}")
        tenant_id = account["user"]["tenant_id"]
        db = database.connect(tenant_id)
        accounts[tag] = {
            "tenant_id": tenant_id,
            "user_id": account["user"]["id"],
            "db": db,
        }
    return accounts


def _document(db, tenant_id: str, kb_id: str, user_id: str, filename: str) -> str:
    document_id = str(uuid.uuid4())
    db.execute(
        "INSERT INTO documents(id,tenant_id,knowledge_base_id,filename,media_type,content,byte_size,"
        "version,status,checksum,created_by) "
        "VALUES(?,?,?,?,'text/markdown','x',1,1,'indexed',?,?)",
        (document_id, tenant_id, kb_id, filename, uuid.uuid4().hex, user_id),
    )
    db.commit()
    return document_id


def test_facts_are_invisible_across_tenants_even_without_where_filter():
    accounts = _seed_tenants()
    try:
        for tag, marker in (("A", "张三负责 Alpha 项目"), ("B", "李四负责 Beta 项目")):
            entry = accounts[tag]
            kb_id = str(uuid.uuid4())
            entry["db"].execute(
                "INSERT INTO knowledge_bases(id,tenant_id,name,created_by) VALUES(?,?,'KB',?)",
                (kb_id, entry["tenant_id"], entry["user_id"]),
            )
            entry["db"].commit()
            document_id = _document(
                entry["db"], entry["tenant_id"], kb_id, entry["user_id"], f"{tag}.md"
            )
            memory_governance.propose_fact_candidate(
                entry["db"], entry["tenant_id"],
                subject=marker, predicate="RESPONSIBLE_FOR", object_value="项目",
                valid_from=datetime(2025, 1, 1, tzinfo=UTC),
                source_document_id=document_id, quote=marker,
            )
            entry["db"].commit()

        # FORCE RLS：即使 SQL 不带 tenant_id 过滤，运行时角色也只能看到本租户的行。
        for tag in ("A", "B"):
            rows = _runtime_rows(accounts[tag]["tenant_id"], "SELECT subject FROM fact_candidates")
            subjects = {str(row["subject"]) for row in rows}
            assert len(subjects) == 1, subjects
            other_marker = "李四负责 Beta 项目" if tag == "A" else "张三负责 Alpha 项目"
            assert other_marker not in subjects

        # 服务层列表接口同样只出本租户候选。
        listed = memory_governance.list_fact_candidates(
            accounts["A"]["db"], accounts["A"]["tenant_id"]
        )
        assert [item["subject"] for item in listed] == ["张三负责 Alpha 项目"]
    finally:
        for entry in accounts.values():
            entry["db"].close()


def test_agent_memories_and_summaries_are_tenant_scoped():
    from services.agent_runtime.memory import load_memories, store_memory

    accounts = _seed_tenants()
    try:
        memory_ids = {}
        for tag, content in (("A", "用户偏好深色主题"), ("B", "用户偏好浅色主题")):
            entry = accounts[tag]
            memory_ids[tag] = store_memory(
                entry["db"], entry["tenant_id"], entry["user_id"], content, kind="preference",
            )
            conversation_id = str(uuid.uuid4())
            entry["db"].execute(
                "INSERT INTO agent_conversations(id,tenant_id,user_id,title) VALUES(?,?,?,'T')",
                (conversation_id, entry["tenant_id"], entry["user_id"]),
            )
            entry["db"].execute(
                "INSERT INTO conversation_summaries(id,tenant_id,conversation_id,summary,content_hash) "
                "VALUES(?,?,?,?,?)",
                (str(uuid.uuid4()), entry["tenant_id"], conversation_id,
                 f"{tag} 的会话摘要", uuid.uuid4().hex),
            )
            entry["db"].commit()

        for tag in ("A", "B"):
            db, tenant_id, user_id = (
                accounts[tag]["db"], accounts[tag]["tenant_id"], accounts[tag]["user_id"],
            )
            other = "浅色主题" if tag == "A" else "深色主题"
            # 不带 tenant_id 过滤的裸查询被 RLS 拦死（运行时角色验证）。
            memory_rows = _runtime_rows(tenant_id, "SELECT content FROM agent_memories")
            summary_rows = _runtime_rows(tenant_id, "SELECT summary FROM conversation_summaries")
            assert len(memory_rows) == 1, [str(r["content"]) for r in memory_rows]
            assert len(summary_rows) == 1
            assert other not in str(memory_rows[0]["content"])

            recalled = load_memories(db, tenant_id, user_id, query="偏好")
            contents = " ".join(str(item.get("content", "")) for item in recalled)
            assert other not in contents
    finally:
        for entry in accounts.values():
            entry["db"].close()


def test_candidate_decision_cannot_touch_other_tenant():
    accounts = _seed_tenants()
    try:
        entry_a, entry_b = accounts["A"], accounts["B"]
        candidate_b = memory_governance.propose_fact_candidate(
            entry_b["db"], entry_b["tenant_id"],
            subject="王五", predicate="RESPONSIBLE_FOR", object_value="Gamma",
            valid_from=datetime(2025, 2, 1, tzinfo=UTC),
        )
        entry_b["db"].commit()

        # A 的管理员拿着 B 的候选 id 决策 → 查不到（LookupError），B 的候选不受影响。
        try:
            memory_governance.decide_fact_candidate(
                entry_a["db"], entry_a["tenant_id"], candidate_b, approve=True,
            )
            raised = False
        except LookupError:
            raised = True
        assert raised

        row = entry_b["db"].execute(
            "SELECT status FROM fact_candidates WHERE id=? AND tenant_id=?",
            (candidate_b, entry_b["tenant_id"]),
        ).fetchone()
        assert str(row["status"]) == "pending"
    finally:
        for entry in accounts.values():
            entry["db"].close()
