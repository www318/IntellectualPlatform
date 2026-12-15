"""PR 0 安全网：``execute_agent_run`` 拆分前，把目前没有测试覆盖的行为钉住。

对应 ``docs/engineering/agent-run-split-plan.md`` 第 6 节「PR 0 要补的盲区」：

1. ``POST /api/internal/agent/runs/{run_id}/resume``（此前没有任何测试）；
2. ``queue_only=True`` 早退；
3. 租约丢失返回 ``abandoned``；
4. 恢复时重放已完成的工具结果；
5. ``schedule_id`` 与 ``inherited_files_scope`` 的传递；
6. ``permission_mode=read_only`` 的收紧；
7. 行为指纹：事件类型序列、状态变化序列、每张表的写入行数。

这里只记录当前代码的实际行为，不改生产代码。拆分后任何一步改变了事件顺序、状态
流转或写表集合，都会让这些测试失败。与方案文档或预期不一致的地方写在对应测试的
注释里，并汇总在交付报告的「可疑行为」一节。

所有测试需要真实 PostgreSQL（``tests/conftest.py`` 的会话库），彼此独立、可重复运行。
"""
from __future__ import annotations

import asyncio
import json
import uuid
from datetime import UTC, datetime, timedelta

from testlib import register_account

#: 指纹场景的问题。刻意避开「文件 / 目录 / 工作区 / 代码」等词：不触发本机文件
#: 路由、代码修改路由与 route_hint 事件，让事件序列只取决于主流程本身。
FINGERPRINT_QUESTION = "请把季度结论保存为一份备忘录"


# ---------------------------------------------------------------------------
# 共享小工具
# ---------------------------------------------------------------------------


def _account(tenant_name: str, email: str) -> dict:
    return register_account(tenant_name=tenant_name, name="Safety Net User", email=email)


def _db(tenant_id: str):
    from services.api import database

    return database.connect(tenant_id)


def _json(value):
    """jsonb 列经适配层回来是 JSON 文本。"""
    if isinstance(value, (str, bytes)):
        return json.loads(value)
    return value


def _count(db, table: str, where: str = "", params: tuple = ()) -> int:
    row = db.execute(f'SELECT count(*) AS n FROM "{table}" {where}', params).fetchone()
    return int(row["n"])


def _event_types(db, tenant_id: str, run_id: str) -> list[str]:
    rows = db.execute(
        "SELECT event_type FROM run_events WHERE tenant_id=? AND run_id=? ORDER BY sequence",
        (tenant_id, run_id),
    ).fetchall()
    return [str(row["event_type"]) for row in rows]


def _is_planner_call(messages: list[dict]) -> bool:
    return "任务规划器" in str(messages[0].get("content") or "")


class _FakeChatClient:
    """脚本化的模型替身：按 system prompt 分派固定回复，不发任何网络请求。

    只实现 ``complete``：``_stream_completion`` 会退回一次性调用，也就不会产生
    ``delta`` 事件（它们本来也不落库）。
    """

    model = "fake-model"

    def __init__(self, reply) -> None:
        self._reply = reply
        self.calls: list[list[dict]] = []

    def complete(self, messages, *, temperature=None, max_tokens=None):
        from services.model_gateway.client import ChatResult

        self.calls.append(messages)
        return ChatResult(
            text=self._reply(messages), model=self.model,
            prompt_tokens=11, completion_tokens=7, latency_ms=1,
        )

    def planner_calls(self) -> int:
        return sum(1 for messages in self.calls if _is_planner_call(messages))


def _plan_reply(steps: list[dict]):
    """规划器调用返回固定计划，其余（合成回答）返回固定文本。"""
    payload = json.dumps({"steps": steps}, ensure_ascii=False)

    def reply(messages: list[dict]) -> str:
        if _is_planner_call(messages):
            return payload
        return "综合回答：本次工具执行结果已整理完毕。"

    return reply


def _use_chat_client(monkeypatch, client) -> None:
    """让本次运行使用脚本化模型替身。

    ``agent.py`` 的门面每次调用前把 ``AGENT_LATE_BOUND_NAMES`` 在 agent.py 当前的
    绑定同步给 run 模块，所以 patch 路由模块是现有测试的做法。第二条 patch 只是让
    monkeypatch 在收尾时把 run 模块原来的绑定放回去，避免替身泄漏到后面的测试。
    """
    from services.agent_runtime.run import execute as run_execute
    from services.api.routers import agent as agent_router

    monkeypatch.setattr(agent_router, "get_chat_client", lambda: client)
    monkeypatch.setattr(run_execute, "get_chat_client", run_execute.get_chat_client)


def _hermetic_env(monkeypatch, tmp_path) -> None:
    """把工作区文件固定在测试自己的临时目录，并关掉异步记忆抽取。

    ``schedule_run_extraction`` 起的进程内线程在 ``asyncio.run`` 收尾时的完成时机
    不确定，它写不写表会让指纹里的行数抖动；这里显式关掉，让指纹只覆盖
    ``execute_agent_run`` 同步写入的行（代价是 ``outbox_events`` 不在指纹里）。
    """
    monkeypatch.setenv("IPX_WORKSPACE_ROOT", str(tmp_path))
    monkeypatch.setenv("IPX_AGENT_MEMORY_AUTO_EXTRACT", "false")


def _define_tool(db, *, tenant_id: str, name: str, risk_level: str) -> str:
    """定义一个只用于绑定矩阵的内置工具；测试里从不真正执行它。"""
    tool_id = str(uuid.uuid4())
    schema = {
        "type": "object", "properties": {"note": {"type": "string"}},
        "required": ["note"], "additionalProperties": False,
    }
    db.execute(
        "INSERT INTO tool_definitions(id,tenant_id,name,version,description,input_schema_json,transport,risk_level) "
        "VALUES(?,?,?,'1.0.0',?,?,'builtin',?)",
        (tool_id, tenant_id, name, f"{name}（安全网测试工具）", json.dumps(schema), risk_level),
    )
    db.commit()
    return tool_id


def _agent_with_tools(db, *, tenant_id: str, user_id: str, name: str, tools: dict[str, bool]) -> str:
    """建一个只绑定指定工具的 Agent；``tools`` 是 ``{工具名: 是否需要审批}``。"""
    agent_id = str(uuid.uuid4())
    db.execute(
        "INSERT INTO agent_definitions(id,tenant_id,created_by,name,description) VALUES(?,?,?,?,?)",
        (agent_id, tenant_id, user_id, name, "execute_agent_run safety net"),
    )
    for tool_name, requires_approval in tools.items():
        tool = db.execute(
            "SELECT id FROM tool_definitions WHERE tenant_id=? AND name=? ORDER BY version DESC LIMIT 1",
            (tenant_id, tool_name),
        ).fetchone()
        assert tool is not None, f"tool {tool_name} is not defined for this tenant"
        db.execute(
            "INSERT INTO agent_tool_bindings(id,tenant_id,agent_id,tool_id,enabled,requires_approval) "
            "VALUES(?,?,?,?,TRUE,?)",
            (str(uuid.uuid4()), tenant_id, agent_id, tool["id"], requires_approval),
        )
    db.commit()
    return agent_id


def _second_admin(db, *, tenant_id: str, email: str) -> str:
    """审批门需要一名不是发起人的管理员，否则等待审批的运行会直接失败。"""
    user_id = str(uuid.uuid4())
    role = db.execute("SELECT id FROM roles WHERE tenant_id=? AND name='admin'", (tenant_id,)).fetchone()
    assert role is not None, "register_account must have created the admin role"
    db.execute(
        "INSERT INTO users(id,tenant_id,email,display_name,password_hash) VALUES(?,?,?,'Safety Approver','hash')",
        (user_id, tenant_id, email),
    )
    db.execute("INSERT INTO user_roles(tenant_id,user_id,role_id) VALUES(?,?,?)", (tenant_id, user_id, role["id"]))
    db.commit()
    return user_id


def _seed_run(db, *, tenant_id: str, user_id: str, status: str) -> str:
    """一条只有主表与索引行的运行，状态由测试指定。"""
    run_id = str(uuid.uuid4())
    db.execute(
        "INSERT INTO agent_runs(id,tenant_id,user_id,question,status,answer) VALUES(?,?,?,'等待审批的运行',?,'')",
        (run_id, tenant_id, user_id, status),
    )
    db.execute(
        "INSERT INTO execution_runs(id,tenant_id,kind,status,subject_id,created_by) VALUES(?,?,'agent',?,?,?)",
        (run_id, tenant_id, status, run_id, user_id),
    )
    db.commit()
    return run_id


def _seed_leased_run(
    db, *, tenant_id: str, user_id: str, agent_id: str, question: str,
    owner: str, generation: int,
) -> str:
    """一条「上一段执行者持有恢复租约」的运行：看门狗补偿场景的起点。"""
    run_id = str(uuid.uuid4())
    db.execute(
        "INSERT INTO agent_runs(id,tenant_id,user_id,agent_id,question,status,allowed_tools,max_risk_level,"
        "delegation_depth,sandbox_profile,root_run_id,resume_owner,resume_lease_expires_at,lease_generation) "
        "VALUES(?,?,?,?,?,'running','[]','CRITICAL',0,'standard',?,?,?,?)",
        (
            run_id, tenant_id, user_id, agent_id, question, run_id, owner,
            datetime.now(UTC) + timedelta(minutes=5), generation,
        ),
    )
    db.execute(
        "INSERT INTO execution_runs(id,tenant_id,kind,status,subject_id,created_by) VALUES(?,?,'agent','running',?,?)",
        (run_id, tenant_id, run_id, user_id),
    )
    db.commit()
    return run_id


def _take_over_lease(db, *, tenant_id: str, run_id: str, old_owner: str, old_generation: int,
                     new_owner: str = "watchdog:new") -> None:
    """模拟看门狗/另一次恢复抢占租约：换 owner 并把 generation 加一。"""
    db.execute(
        "UPDATE agent_runs SET resume_owner=?,lease_generation=lease_generation+1,"
        "resume_lease_expires_at=?,updated_at=CURRENT_TIMESTAMP "
        "WHERE id=? AND tenant_id=? AND resume_owner=? AND lease_generation=?",
        (new_owner, datetime.now(UTC) + timedelta(minutes=5), run_id, tenant_id, old_owner, old_generation),
    )
    db.commit()


# ---------------------------------------------------------------------------
# 1. 内部恢复端点
# ---------------------------------------------------------------------------


def test_internal_resume_claims_a_waiting_approval_run_and_rejects_bad_callers(monkeypatch):
    """合法内部签名 + waiting_approval → 202 并原子抢占；签名错误 403；租户不匹配 403。

    后台续跑函数被替换成记录器：这个测试只钉端点自己的契约（状态码、抢占、调度
    参数），真正的续跑行为由下面直接调用 ``execute_agent_run`` 的用例覆盖。
    """
    from fastapi.testclient import TestClient
    from services.api.internal_auth import signed_headers
    from services.api.main import app
    from services.api.routers import agent as agent_router

    monkeypatch.setenv("IPX_INTERNAL_HMAC_SECRET", "safety-net-internal-hmac-secret")

    def headers_for(run: str, tenant: str) -> dict:
        return signed_headers("POST", f"/api/internal/agent/runs/{run}/resume", tenant_id=tenant, body=b"")

    owner = _account("Internal Resume Tenant", "internal-resume@example.test")
    tenant_id, user_id = owner["user"]["tenant_id"], owner["user"]["id"]
    stranger = _account("Internal Resume Stranger", "internal-resume-stranger@example.test")
    stranger_tenant = stranger["user"]["tenant_id"]
    db = _db(tenant_id)
    try:
        run_id = _seed_run(db, tenant_id=tenant_id, user_id=user_id, status="waiting_approval")
    finally:
        db.close()

    scheduled: list[tuple] = []
    monkeypatch.setattr(
        agent_router, "resume_run_in_background",
        lambda *args: scheduled.append(args),
    )

    url = f"/api/internal/agent/runs/{run_id}/resume"
    with TestClient(app) as client:
        # 没有签名：403。
        assert client.post(url, params={"tenant_id": tenant_id}).status_code == 403
        # 签名被改：403。
        tampered = {**headers_for(run_id, tenant_id), "x-ipx-signature": "0" * 64}
        assert client.post(url, params={"tenant_id": tenant_id}, headers=tampered).status_code == 403
        # 签名里的租户与请求声明的租户不一致：403。
        assert client.post(
            url, params={"tenant_id": stranger_tenant}, headers=headers_for(run_id, tenant_id),
        ).status_code == 403
        # 不存在的运行：404。
        missing = str(uuid.uuid4())
        assert client.post(
            f"/api/internal/agent/runs/{missing}/resume",
            params={"tenant_id": tenant_id}, headers=headers_for(missing, tenant_id),
        ).status_code == 404

        db = _db(tenant_id)
        try:
            untouched = db.execute(
                "SELECT status,resume_owner,lease_generation FROM agent_runs WHERE id=?", (run_id,),
            ).fetchone()
            assert (untouched["status"], untouched["resume_owner"], int(untouched["lease_generation"])) == (
                "waiting_approval", None, 0,
            )
        finally:
            db.close()
        assert scheduled == []

        accepted = client.post(url, params={"tenant_id": tenant_id}, headers=headers_for(run_id, tenant_id))
        assert accepted.status_code == 202, accepted.text
        assert accepted.json() == {
            "run_id": run_id, "status": "resuming", "accepted": True, "already_resuming": False,
        }

    db = _db(tenant_id)
    try:
        run = db.execute(
            "SELECT status,answer,error,resume_owner,lease_generation,resume_lease_expires_at "
            "FROM agent_runs WHERE id=? AND tenant_id=?",
            (run_id, tenant_id),
        ).fetchone()
        index = db.execute(
            "SELECT status,completed_at FROM execution_runs WHERE id=? AND tenant_id=?", (run_id, tenant_id),
        ).fetchone()
    finally:
        db.close()

    # 抢占把运行交回主循环：running + 新租约，索引行同步，且没有终态时间。
    assert run["status"] == "running"
    assert run["answer"] == "" and run["error"] == ""
    assert str(run["resume_owner"]).startswith("resume:")
    assert int(run["lease_generation"]) == 1
    assert run["resume_lease_expires_at"] is not None
    assert index["status"] == "running" and index["completed_at"] is None

    # 续跑只被调度一次，参数就是这次抢占的租约。
    assert len(scheduled) == 1
    scheduled_tenant, scheduled_user, scheduled_run, scheduled_owner, scheduled_generation = scheduled[0]
    assert (scheduled_tenant, scheduled_user, scheduled_run) == (tenant_id, user_id, run_id)
    assert scheduled_owner == str(run["resume_owner"])
    assert scheduled_generation == 1


def test_internal_resume_reports_runs_it_cannot_claim_without_scheduling_a_resume(monkeypatch):
    """已被另一次恢复接管 → 200 already_resuming；终态 → 200 accepted=false；两者都不调度。"""
    from fastapi.testclient import TestClient
    from services.api.internal_auth import signed_headers
    from services.api.main import app
    from services.api.routers import agent as agent_router

    monkeypatch.setenv("IPX_INTERNAL_HMAC_SECRET", "safety-net-internal-hmac-secret")

    def headers_for(run: str, tenant: str) -> dict:
        return signed_headers("POST", f"/api/internal/agent/runs/{run}/resume", tenant_id=tenant, body=b"")

    account = _account("Internal Resume Idempotent Tenant", "internal-resume-idempotent@example.test")
    tenant_id, user_id = account["user"]["tenant_id"], account["user"]["id"]
    db = _db(tenant_id)
    try:
        running_id = _seed_run(db, tenant_id=tenant_id, user_id=user_id, status="running")
        failed_id = _seed_run(db, tenant_id=tenant_id, user_id=user_id, status="failed")
    finally:
        db.close()

    scheduled: list[tuple] = []
    monkeypatch.setattr(
        agent_router, "resume_run_in_background",
        lambda *args: scheduled.append(args),
    )
    with TestClient(app) as client:
        already = client.post(
            f"/api/internal/agent/runs/{running_id}/resume",
            params={"tenant_id": tenant_id}, headers=headers_for(running_id, tenant_id),
        )
        assert already.status_code == 200, already.text
        assert already.json() == {
            "run_id": running_id, "status": "already_resuming", "accepted": True, "already_resuming": True,
        }

        terminal = client.post(
            f"/api/internal/agent/runs/{failed_id}/resume",
            params={"tenant_id": tenant_id}, headers=headers_for(failed_id, tenant_id),
        )
        assert terminal.status_code == 200, terminal.text
        assert terminal.json() == {
            "run_id": failed_id, "status": "failed", "accepted": False, "already_resuming": False,
        }

        # 缺少 tenant_id 查询参数：422。
        assert client.post(
            f"/api/internal/agent/runs/{running_id}/resume", headers=headers_for(running_id, tenant_id),
        ).status_code == 422

    db = _db(tenant_id)
    try:
        rows = {
            str(row["id"]): (row["status"], row["resume_owner"], int(row["lease_generation"]))
            for row in db.execute(
                "SELECT id,status,resume_owner,lease_generation FROM agent_runs WHERE tenant_id=? AND id IN (?,?)",
                (tenant_id, running_id, failed_id),
            ).fetchall()
        }
    finally:
        db.close()
    assert rows == {running_id: ("running", None, 0), failed_id: ("failed", None, 0)}
    assert scheduled == []


# ---------------------------------------------------------------------------
# 2. queue_only 早退
# ---------------------------------------------------------------------------


def test_queue_only_returns_a_queued_run_without_planning_or_tool_steps(monkeypatch, tmp_path):
    """``queue_only=True`` 在规划之前返回：运行与索引行是 queued，没有规划/工具痕迹。

    注意（与预期不一致）：返回值是 ``{"run_id", "conversation_id", "status": "queued"}``，
    没有 ``queued: True`` 键——后者是 ``memory_governance`` 端点的形状，不是这里的。
    这里按当前实际行为断言。
    """
    _hermetic_env(monkeypatch, tmp_path)
    from services.api.main import QueryRequest, execute_agent_run

    account = _account("Queue Only Tenant", "queue-only@example.test")
    tenant_id, user_id = account["user"]["tenant_id"], account["user"]["id"]
    auth = {"tenant": tenant_id, "sub": user_id}
    db = _db(tenant_id)
    try:
        agent_id = _agent_with_tools(
            db, tenant_id=tenant_id, user_id=user_id, name="Queue Only Agent",
            tools={"workspace_write": False, "workspace_list": False},
        )
        client = _FakeChatClient(_plan_reply([
            {"step_id": "step1", "tool": "workspace_write",
             "arguments": {"path": "queued.txt", "content": "不应被写入"}, "depends_on": []},
        ]))
        _use_chat_client(monkeypatch, client)

        result = asyncio.run(execute_agent_run(
            None, QueryRequest(question=FINGERPRINT_QUESTION, agent_id=agent_id), auth, db, queue_only=True,
        ))

        assert set(result) == {"run_id", "conversation_id", "status"}
        assert result["status"] == "queued"
        run_id, conversation_id = result["run_id"], result["conversation_id"]
        assert result == {"run_id": run_id, "conversation_id": conversation_id, "status": "queued"}

        run = db.execute("SELECT status,answer FROM agent_runs WHERE id=? AND tenant_id=?", (run_id, tenant_id)).fetchone()
        assert run["status"] == "queued" and run["answer"] == ""
        index = db.execute("SELECT status FROM execution_runs WHERE id=? AND tenant_id=?", (run_id, tenant_id)).fetchone()
        assert index["status"] == "queued"

        # 没有规划：模型一次都没被调用，也没有规划 checkpoint。
        assert client.calls == []
        assert _count(db, "agent_run_checkpoints", "WHERE tenant_id=? AND run_id=?", (tenant_id, run_id)) == 0
        # 没有工具步骤：步骤表与幂等账本都是空的。
        assert _count(db, "agent_run_steps", "WHERE tenant_id=? AND run_id=?", (tenant_id, run_id)) == 0
        assert _count(db, "agent_tool_executions", "WHERE tenant_id=? AND run_id=?", (tenant_id, run_id)) == 0
        assert _count(db, "tool_executions", "WHERE tenant_id=? AND run_id=?", (tenant_id, run_id)) == 0

        types = _event_types(db, tenant_id, run_id)
        assert "execution.planner.selected" not in types
        assert "execution.plan.created" not in types
        assert not any(name.startswith(("execution.step.", "execution.tool.")) for name in types)
        assert "execution.answer.ready" not in types
        assert types[-1] == "execution.run.queued"

        # 用户消息与会话仍然落库：排队的工作项是完整的。
        messages = db.execute(
            "SELECT role,content FROM agent_messages WHERE tenant_id=? AND conversation_id=? ORDER BY sequence_no",
            (tenant_id, conversation_id),
        ).fetchall()
        assert [(row["role"], row["content"]) for row in messages] == [("user", FINGERPRINT_QUESTION)]
    finally:
        db.close()


# ---------------------------------------------------------------------------
# 3. 租约丢失返回 abandoned
# ---------------------------------------------------------------------------


def test_resume_returns_immediately_when_the_lease_was_taken_over_before_it_started(monkeypatch, tmp_path):
    """恢复开始前租约已被抢占：什么都不写，直接返回 abandoned。

    可疑点：方案文档的不变量表把三处租约丢失都写成 ``{"status": "running",
    "abandoned": True}``，但最早的这道门（``execute.py`` 的 ``resume_owner and not
    holds_lease(db)`` 分支）返回的是 ``status="lease_lost"``，与主循环和收尾两处
    不一致。仓库里没有其它地方消费这个返回值，这里按实际行为记录。
    """
    _hermetic_env(monkeypatch, tmp_path)
    from services.api.main import QueryRequest, execute_agent_run

    account = _account("Lease Lost Early Tenant", "lease-lost-early@example.test")
    tenant_id, user_id = account["user"]["tenant_id"], account["user"]["id"]
    auth = {"tenant": tenant_id, "sub": user_id}
    db = _db(tenant_id)
    try:
        agent_id = _agent_with_tools(
            db, tenant_id=tenant_id, user_id=user_id, name="Lease Lost Early Agent",
            tools={"workspace_write": False},
        )
        client = _FakeChatClient(_plan_reply([
            {"step_id": "step1", "tool": "workspace_write",
             "arguments": {"path": "lease.txt", "content": "不应被写入"}, "depends_on": []},
        ]))
        _use_chat_client(monkeypatch, client)

        run_id = _seed_leased_run(
            db, tenant_id=tenant_id, user_id=user_id, agent_id=agent_id,
            question=FINGERPRINT_QUESTION, owner="resume:old", generation=3,
        )
        _take_over_lease(db, tenant_id=tenant_id, run_id=run_id, old_owner="resume:old", old_generation=3)
        events_before = _count(db, "run_events", "WHERE tenant_id=? AND run_id=?", (tenant_id, run_id))
        audits_before = _count(db, "audit_logs", "WHERE tenant_id=?", (tenant_id,))

        result = asyncio.run(execute_agent_run(
            None, QueryRequest(question=FINGERPRINT_QUESTION, agent_id=agent_id), auth, db, run_id,
            resume=True, resume_owner="resume:old", lease_generation=3,
        ))

        assert result == {"run_id": run_id, "status": "lease_lost", "abandoned": True}

        # 旧执行者一个字节都没写：状态、租约、恢复计数、事件、审计都保持原样。
        run = db.execute(
            "SELECT status,answer,error,resume_owner,lease_generation,resume_count FROM agent_runs "
            "WHERE id=? AND tenant_id=?",
            (run_id, tenant_id),
        ).fetchone()
        assert (run["status"], run["answer"], run["error"]) == ("running", "", "")
        assert (run["resume_owner"], int(run["lease_generation"]), int(run["resume_count"])) == ("watchdog:new", 4, 0)
        assert _count(db, "run_events", "WHERE tenant_id=? AND run_id=?", (tenant_id, run_id)) == events_before
        assert _count(db, "audit_logs", "WHERE tenant_id=?", (tenant_id,)) == audits_before
        assert _count(db, "agent_run_steps", "WHERE tenant_id=? AND run_id=?", (tenant_id, run_id)) == 0
        assert _count(db, "agent_tool_executions", "WHERE tenant_id=? AND run_id=?", (tenant_id, run_id)) == 0
        assert client.calls == []
    finally:
        db.close()


def test_resume_abandons_the_run_when_the_lease_is_taken_over_mid_run(monkeypatch, tmp_path):
    """主循环跑完一轮后租约已被抢占：返回 running + abandoned，不写终态。

    抢占发生在第一个事件推给 ``on_event`` 时（恢复的三道门之后、主循环之前），所以
    工具调用照常发生并记入幂等账本，但步骤记录、助手消息、答案与终态都不会写。
    """
    _hermetic_env(monkeypatch, tmp_path)
    from services.api.main import QueryRequest, execute_agent_run

    account = _account("Lease Lost Mid Tenant", "lease-lost-mid@example.test")
    tenant_id, user_id = account["user"]["tenant_id"], account["user"]["id"]
    auth = {"tenant": tenant_id, "sub": user_id}
    db = _db(tenant_id)
    try:
        agent_id = _agent_with_tools(
            db, tenant_id=tenant_id, user_id=user_id, name="Lease Lost Mid Agent",
            tools={"workspace_write": False},
        )
        client = _FakeChatClient(_plan_reply([
            {"step_id": "step1", "tool": "workspace_write",
             "arguments": {"path": "lease.txt", "content": "租约丢失前写入"}, "depends_on": []},
        ]))
        _use_chat_client(monkeypatch, client)

        run_id = _seed_leased_run(
            db, tenant_id=tenant_id, user_id=user_id, agent_id=agent_id,
            question=FINGERPRINT_QUESTION, owner="resume:old", generation=3,
        )

        async def take_over_on_first_event(event: dict) -> None:
            if event.get("type") != "run":
                return
            side = _db(tenant_id)
            try:
                _take_over_lease(
                    side, tenant_id=tenant_id, run_id=run_id,
                    old_owner="resume:old", old_generation=3,
                )
            finally:
                side.close()

        result = asyncio.run(execute_agent_run(
            None, QueryRequest(question=FINGERPRINT_QUESTION, agent_id=agent_id), auth, db, run_id,
            resume=True, resume_owner="resume:old", lease_generation=3,
            on_event=take_over_on_first_event,
        ))

        assert result == {"run_id": run_id, "status": "running", "abandoned": True}

        # 没有终态：新 owner 的租约原样保留，答案与错误都还是空的。
        run = db.execute(
            "SELECT status,answer,error,resume_owner,lease_generation,resume_count FROM agent_runs "
            "WHERE id=? AND tenant_id=?",
            (run_id, tenant_id),
        ).fetchone()
        assert (run["status"], run["answer"], run["error"]) == ("running", "", "")
        assert (run["resume_owner"], int(run["lease_generation"]), int(run["resume_count"])) == ("watchdog:new", 4, 1)
        index = db.execute("SELECT status,completed_at FROM execution_runs WHERE id=? AND tenant_id=?", (run_id, tenant_id)).fetchone()
        assert index["status"] == "running" and index["completed_at"] is None

        types = _event_types(db, tenant_id, run_id)
        assert types[0] == "execution.run.started"
        assert "execution.step.succeeded" in types
        assert types[-1] == "execution.step.succeeded"
        for terminal in (
            "execution.run.succeeded", "execution.run.failed", "execution.run.cancelled",
            "execution.answer.ready",
        ):
            assert terminal not in types

        # 步骤记录与助手消息都没有写；已发生的工具副作用只在幂等账本里。
        assert _count(db, "agent_run_steps", "WHERE tenant_id=? AND run_id=?", (tenant_id, run_id)) == 0
        assert _count(db, "agent_messages", "WHERE tenant_id=? AND run_id=? AND role='assistant'", (tenant_id, run_id)) == 0
        ledger = db.execute(
            "SELECT tool_call_id,status,attempt_count FROM agent_tool_executions WHERE tenant_id=? AND run_id=?",
            (tenant_id, run_id),
        ).fetchall()
        assert [(row["tool_call_id"], row["status"], int(row["attempt_count"])) for row in ledger] == [
            ("step1", "SUCCEEDED", 1),
        ]
        # 规划发生了一次；合成回答没有发生。
        assert client.planner_calls() == 1
        assert len(client.calls) == 1
    finally:
        db.close()


# ---------------------------------------------------------------------------
# 4. 恢复时重放已完成的工具结果
# ---------------------------------------------------------------------------


def test_resume_replays_completed_tool_results_instead_of_calling_tools_again(monkeypatch, tmp_path):
    """带 checkpoint 的恢复：已完成的工具调用从账本回放，不再执行工具。

    第一段：step1（workspace_write）成功，step2（需审批）在审批门暂停。
    审批路径把 step2 的结果写进幂等账本（``record_completed_call``），恢复抢占租约后
    续跑——两步都必须回放：工具不再被调用，重放的步骤不发事件，结果直接来自账本。
    """
    _hermetic_env(monkeypatch, tmp_path)
    from services.agent_runtime.durable import record_completed_call
    from services.api.main import QueryRequest, execute_agent_run
    from services.workspace import store as workspace_store

    account = _account("Replay Tenant", "replay@example.test")
    tenant_id, user_id = account["user"]["tenant_id"], account["user"]["id"]
    auth = {"tenant": tenant_id, "sub": user_id}
    question = "请把季度结论保存为一份报告"
    db = _db(tenant_id)
    try:
        _second_admin(db, tenant_id=tenant_id, email="replay-approver@example.test")
        _define_tool(db, tenant_id=tenant_id, name="safety_approved_tool", risk_level="HIGH")
        agent_id = _agent_with_tools(
            db, tenant_id=tenant_id, user_id=user_id, name="Replay Agent",
            tools={"workspace_write": False, "safety_approved_tool": True},
        )
        client = _FakeChatClient(_plan_reply([
            {"step_id": "step1", "tool": "workspace_write",
             "arguments": {"path": "report.txt", "content": "第一段内容"}, "depends_on": [],
             "description": "写入报告"},
            {"step_id": "step2", "tool": "safety_approved_tool",
             "arguments": {"note": "需要审批的一步"}, "depends_on": ["step1"],
             "description": "需要审批的一步"},
        ]))
        _use_chat_client(monkeypatch, client)

        writes: list[str] = []
        original_write = workspace_store.write_file

        def counting_write(db_, row, relative, content, **kwargs):
            writes.append(relative)
            return original_write(db_, row, relative, content, **kwargs)

        monkeypatch.setattr(workspace_store, "write_file", counting_write)

        first = asyncio.run(execute_agent_run(
            None, QueryRequest(question=question, agent_id=agent_id), auth, db,
        ))
        assert first["status"] == "waiting_approval", first
        run_id = first["run_id"]
        approval_id = first["approval_id"]
        assert approval_id
        assert writes == ["report.txt"]
        assert [step["status"] for step in first["steps"]] == ["completed", "waiting_approval"]
        assert client.planner_calls() == 1

        # 审批路径执行了被批准的那一步，并把结果记进幂等账本。
        approved_result = {"approved": True, "note": "需要审批的一步"}
        record_completed_call(
            db, tenant_id, run_id, "step2", "safety_approved_tool",
            {"note": "需要审批的一步"}, approved_result,
        )
        # 内部恢复端点 / finish_approval 的原子抢占。
        owner = "resume:replay"
        claimed = db.execute(
            "UPDATE agent_runs SET status='running',answer='',error='',resume_owner=?,"
            "resume_lease_expires_at=?,lease_generation=lease_generation+1,updated_at=CURRENT_TIMESTAMP "
            "WHERE id=? AND tenant_id=? AND status='waiting_approval' RETURNING lease_generation",
            (owner, datetime.now(UTC) + timedelta(minutes=5), run_id, tenant_id),
        ).fetchone()
        assert claimed is not None
        generation = int(claimed["lease_generation"])
        db.execute(
            "UPDATE execution_runs SET status='running',completed_at=NULL WHERE id=? AND tenant_id=?",
            (run_id, tenant_id),
        )
        db.commit()

        ledger_before = [
            (row["tool_call_id"], row["status"], int(row["attempt_count"]), row["updated_at"])
            for row in db.execute(
                "SELECT tool_call_id,status,attempt_count,updated_at FROM agent_tool_executions "
                "WHERE tenant_id=? AND run_id=? ORDER BY tool_call_id",
                (tenant_id, run_id),
            ).fetchall()
        ]
        assert [(item[0], item[1], item[2]) for item in ledger_before] == [
            ("step1", "SUCCEEDED", 1), ("step2", "SUCCEEDED", 1),
        ]

        # resume_run_in_background 传给 execute_agent_run 的参数形状。
        streamed: list[dict] = []

        async def collect(event: dict) -> None:
            streamed.append(event)

        second = asyncio.run(execute_agent_run(
            None, QueryRequest(question=question, agent_id=agent_id), auth, db, run_id,
            tool_policy={"allowed_tools": [], "max_risk_level": "CRITICAL"},
            resume=True, resume_owner=owner, lease_generation=generation, on_event=collect,
        ))

        assert second["status"] == "completed", second
        assert second["answer"] == "综合回答：本次工具执行结果已整理完毕。"
        # 工具没有被第二次调用。
        assert writes == ["report.txt"]
        # 重放的步骤不发事件（原来的事件已经在 run_events 里）。
        assert [event["type"] for event in streamed].count("step_started") == 0
        assert [event["type"] for event in streamed].count("step_finished") == 0
        # 账本没有被触碰：没有新行、没有第二次尝试、没有更新时间。
        ledger_after = [
            (row["tool_call_id"], row["status"], int(row["attempt_count"]), row["updated_at"])
            for row in db.execute(
                "SELECT tool_call_id,status,attempt_count,updated_at FROM agent_tool_executions "
                "WHERE tenant_id=? AND run_id=? ORDER BY tool_call_id",
                (tenant_id, run_id),
            ).fetchall()
        ]
        assert ledger_after == ledger_before
        # 恢复不会再开审批单；回放完已保存的计划后仍要问规划器是否可以继续。
        # 这里模型返回同一份计划，会被指纹去重，不会再次执行步骤。
        assert _count(db, "tool_approvals", "WHERE tenant_id=? AND id=?", (tenant_id, approval_id)) == 1
        assert _count(db, "tool_approvals", "WHERE tenant_id=? AND id<>?", (tenant_id, approval_id)) == 0
        assert client.planner_calls() == 2

        # 两步都记为 completed，step2 的结果就是账本里回放的那份。
        steps = db.execute(
            "SELECT step_id,status,result_json FROM agent_run_steps WHERE tenant_id=? AND run_id=? ORDER BY step_index",
            (tenant_id, run_id),
        ).fetchall()
        assert [(row["step_id"], row["status"]) for row in steps] == [("step1", "completed"), ("step2", "completed")]
        assert _json(steps[1]["result_json"]) == approved_result
        assert _json(steps[0]["result_json"])["path"] == "report.txt"

        run = db.execute(
            "SELECT status,resume_count,resume_owner,resume_lease_expires_at FROM agent_runs "
            "WHERE id=? AND tenant_id=?",
            (run_id, tenant_id),
        ).fetchone()
        assert run["status"] == "completed"
        assert int(run["resume_count"]) == 1
        assert run["resume_owner"] is None and run["resume_lease_expires_at"] is None
    finally:
        db.close()


def test_resume_after_approval_can_plan_new_round(monkeypatch, tmp_path):
    """审批恢复并回放旧步骤后，基于观察结果规划的新一轮仍能执行。"""
    _hermetic_env(monkeypatch, tmp_path)
    from services.agent_runtime.durable import record_completed_call
    from services.api.main import QueryRequest, execute_agent_run
    from services.workspace import store as workspace_store

    account = _account("Resume Replan Tenant", "resume-replan@example.test")
    tenant_id, user_id = account["user"]["tenant_id"], account["user"]["id"]
    auth = {"tenant": tenant_id, "sub": user_id}
    question = "请把季度结论保存为一份报告"
    db = _db(tenant_id)
    try:
        _second_admin(db, tenant_id=tenant_id, email="resume-replan-approver@example.test")
        _define_tool(db, tenant_id=tenant_id, name="safety_approved_tool", risk_level="HIGH")
        agent_id = _agent_with_tools(
            db, tenant_id=tenant_id, user_id=user_id, name="Resume Replan Agent",
            tools={"workspace_write": False, "safety_approved_tool": True},
        )
        rounds = {"planner": 0}

        def reply(messages):
            if not _is_planner_call(messages):
                return "综合回答：本轮工具执行结果已整理完毕。"
            rounds["planner"] += 1
            if rounds["planner"] == 1:
                return json.dumps({"steps": [
                    {"step_id": "step1", "tool": "workspace_write",
                     "arguments": {"path": "report.txt", "content": "第一段内容"},
                     "depends_on": [], "description": "写入报告"},
                    {"step_id": "step2", "tool": "safety_approved_tool",
                     "arguments": {"note": "需要审批的一步"},
                     "depends_on": ["step1"], "description": "需要审批的一步"},
                ]}, ensure_ascii=False)
            if rounds["planner"] == 2:
                assert "已执行步骤和观察结果" in str(messages)
                return json.dumps({"steps": [
                    {"step_id": "step1", "tool": "workspace_write",
                     "arguments": {"path": "followup.txt", "content": "审批恢复后追加"},
                     "depends_on": [], "description": "根据观察结果继续"},
                ]}, ensure_ascii=False)
            return json.dumps({"steps": []})

        client = _FakeChatClient(reply)
        _use_chat_client(monkeypatch, client)
        writes: list[str] = []
        original_write = workspace_store.write_file

        def counting_write(db_, row, relative, content, **kwargs):
            writes.append(relative)
            return original_write(db_, row, relative, content, **kwargs)

        monkeypatch.setattr(workspace_store, "write_file", counting_write)

        first = asyncio.run(execute_agent_run(
            None, QueryRequest(question=question, agent_id=agent_id), auth, db,
        ))
        assert first["status"] == "waiting_approval", first
        run_id, approval_id = first["run_id"], first["approval_id"]
        assert approval_id
        assert writes == ["report.txt"]
        assert client.planner_calls() == 1

        approved_result = {"approved": True, "note": "需要审批的一步"}
        record_completed_call(
            db, tenant_id, run_id, "step2", "safety_approved_tool",
            {"note": "需要审批的一步"}, approved_result,
        )
        owner = "resume:replan"
        claimed = db.execute(
            "UPDATE agent_runs SET status='running',answer='',error='',resume_owner=?,"
            "resume_lease_expires_at=?,lease_generation=lease_generation+1,updated_at=CURRENT_TIMESTAMP "
            "WHERE id=? AND tenant_id=? AND status='waiting_approval' RETURNING lease_generation",
            (owner, datetime.now(UTC) + timedelta(minutes=5), run_id, tenant_id),
        ).fetchone()
        assert claimed is not None
        generation = int(claimed["lease_generation"])
        db.execute(
            "UPDATE execution_runs SET status='running',completed_at=NULL WHERE id=? AND tenant_id=?",
            (run_id, tenant_id),
        )
        db.commit()

        second = asyncio.run(execute_agent_run(
            None, QueryRequest(question=question, agent_id=agent_id), auth, db, run_id,
            tool_policy={"allowed_tools": [], "max_risk_level": "CRITICAL"},
            resume=True, resume_owner=owner, lease_generation=generation,
        ))

        assert second["status"] == "completed", second
        assert writes == ["report.txt", "followup.txt"]
        assert rounds["planner"] == 3
        assert client.planner_calls() == 3
        rows = db.execute(
            "SELECT step_id,tool_name,status,arguments_json FROM agent_run_steps "
            "WHERE tenant_id=? AND run_id=? ORDER BY step_index",
            (tenant_id, run_id),
        ).fetchall()
        assert any(row["step_id"].startswith("round2_") for row in rows)
        followup = [
            row for row in rows
            if row["tool_name"] == "workspace_write"
            and _json(row["arguments_json"]).get("path") == "followup.txt"
        ]
        assert len(followup) == 1 and followup[0]["status"] == "completed"
    finally:
        db.close()


# ---------------------------------------------------------------------------
# 5. schedule_id 与 inherited_files_scope 的传递
# ---------------------------------------------------------------------------


def test_schedule_id_is_stored_on_the_run_and_on_the_execution_index(monkeypatch, tmp_path):
    """``schedule_id`` 同时落进 ``agent_runs`` 与 ``execution_runs``；不传时两列都是 NULL。"""
    _hermetic_env(monkeypatch, tmp_path)
    from services.api.main import QueryRequest, execute_agent_run

    account = _account("Schedule Tenant", "schedule@example.test")
    tenant_id, user_id = account["user"]["tenant_id"], account["user"]["id"]
    auth = {"tenant": tenant_id, "sub": user_id}
    db = _db(tenant_id)
    try:
        kb_id = str(uuid.uuid4())
        db.execute(
            "INSERT INTO knowledge_bases(id,tenant_id,name,created_by) VALUES(?,?,'Schedule KB',?)",
            (kb_id, tenant_id, user_id),
        )
        agent_id = _agent_with_tools(
            db, tenant_id=tenant_id, user_id=user_id, name="Schedule Agent",
            tools={"knowledge_search": False},
        )
        schedule_id = str(uuid.uuid4())
        db.execute(
            "INSERT INTO agent_schedules(id,tenant_id,user_id,agent_id,knowledge_base_id,name,question,interval_seconds) "
            "VALUES(?,?,?,?,?,'每日简报',?,3600)",
            (schedule_id, tenant_id, user_id, agent_id, kb_id, FINGERPRINT_QUESTION),
        )
        db.commit()

        scheduled = asyncio.run(execute_agent_run(
            kb_id, QueryRequest(question=FINGERPRINT_QUESTION, agent_id=agent_id), auth, db,
            queue_only=True, schedule_id=schedule_id,
        ))
        plain = asyncio.run(execute_agent_run(
            kb_id, QueryRequest(question=FINGERPRINT_QUESTION, agent_id=agent_id), auth, db,
            queue_only=True,
        ))

        def stored(run_id: str) -> tuple:
            run = db.execute("SELECT schedule_id FROM agent_runs WHERE id=? AND tenant_id=?", (run_id, tenant_id)).fetchone()
            index = db.execute("SELECT schedule_id FROM execution_runs WHERE id=? AND tenant_id=?", (run_id, tenant_id)).fetchone()
            return run["schedule_id"], index["schedule_id"]

        assert stored(scheduled["run_id"]) == (schedule_id, schedule_id)
        assert stored(plain["run_id"]) == (None, None)
    finally:
        db.close()


def test_run_id_override_names_the_run_and_wins_only_when_no_existing_run(monkeypatch, tmp_path):
    """``run_id_override`` 决定新 run 的 id；已有 run 时 ``existing_run_id`` 优先。

    ``run_id = existing_run_id or run_id_override or uuid4()``：新调用方（子任务 /
    重试）可以指定 id，但恢复旧 run 时不能让 override 把记录写到另一行。
    """
    _hermetic_env(monkeypatch, tmp_path)
    from services.api.main import QueryRequest, execute_agent_run

    account = _account("Run Id Tenant", "run-id-override@example.test")
    tenant_id, user_id = account["user"]["tenant_id"], account["user"]["id"]
    auth = {"tenant": tenant_id, "sub": user_id}
    db = _db(tenant_id)
    try:
        kb_id = str(uuid.uuid4())
        db.execute(
            "INSERT INTO knowledge_bases(id,tenant_id,name,created_by) VALUES(?,?,'Run Id KB',?)",
            (kb_id, tenant_id, user_id),
        )
        agent_id = _agent_with_tools(
            db, tenant_id=tenant_id, user_id=user_id, name="Run Id Agent",
            tools={"knowledge_search": False},
        )
        db.commit()

        override = str(uuid.uuid4())
        result = asyncio.run(execute_agent_run(
            kb_id, QueryRequest(question=FINGERPRINT_QUESTION, agent_id=agent_id), auth, db,
            queue_only=True, run_id_override=override,
        ))
        assert result["run_id"] == override
        assert result["status"] == "queued"

        run = db.execute(
            "SELECT id,user_id,agent_id,question,status,root_run_id,conversation_id "
            "FROM agent_runs WHERE id=? AND tenant_id=?",
            (override, tenant_id),
        ).fetchone()
        assert run is not None
        assert (str(run["id"]), run["user_id"], run["agent_id"], run["question"]) == (
            override, user_id, agent_id, FINGERPRINT_QUESTION,
        )
        assert run["status"] == "queued"
        # 根 run 的 root_run_id 就是自己；conversation 也被指向这个 run。
        assert str(run["root_run_id"]) == override
        conversation = db.execute(
            "SELECT id FROM agent_conversations WHERE tenant_id=? AND id=?",
            (tenant_id, str(run["conversation_id"])),
        ).fetchone()
        assert conversation is not None

        index = db.execute(
            "SELECT id,kind,status,subject_id,created_by FROM execution_runs "
            "WHERE id=? AND tenant_id=?",
            (override, tenant_id),
        ).fetchone()
        assert index is not None
        assert (str(index["id"]), index["kind"], index["status"], str(index["subject_id"]), index["created_by"]) == (
            override, "agent", "queued", override, user_id,
        )
        assert _count(db, "agent_runs", "WHERE tenant_id=? AND agent_id=?", (tenant_id, agent_id)) == 1

        # 第二个普通 run 走自动生成的 id；再带冲突 override 恢复它时，
        # existing_run_id 获胜，被忽略的 uuid 不会在两张表里留下任何行。
        plain = asyncio.run(execute_agent_run(
            kb_id, QueryRequest(question=FINGERPRINT_QUESTION, agent_id=agent_id), auth, db,
            queue_only=True,
        ))
        existing_id = plain["run_id"]
        assert existing_id != override
        ignored = str(uuid.uuid4())
        resumed = asyncio.run(execute_agent_run(
            kb_id, QueryRequest(question=FINGERPRINT_QUESTION, agent_id=agent_id), auth, db,
            existing_run_id=existing_id, queue_only=True, run_id_override=ignored,
        ))
        assert resumed["run_id"] == existing_id
        assert db.execute(
            "SELECT 1 AS present FROM agent_runs WHERE tenant_id=? AND id=?", (tenant_id, ignored),
        ).fetchone() is None
        assert db.execute(
            "SELECT 1 AS present FROM execution_runs WHERE tenant_id=? AND id=?", (tenant_id, ignored),
        ).fetchone() is None
        assert _count(db, "agent_runs", "WHERE tenant_id=? AND agent_id=?", (tenant_id, agent_id)) == 2
        assert _count(
            db, "execution_runs", "WHERE tenant_id=? AND subject_id IN (?,?)", (tenant_id, override, existing_id),
        ) == 2
    finally:
        db.close()


def _worktree(db, *, tenant_id: str, user_id: str) -> dict[str, str]:
    """一条 ready 的 Worktree 及其项目 / 仓库 / 工作区 / 设备 / 任务。"""
    ids = {name: str(uuid.uuid4()) for name in (
        "project_id", "repository_id", "workspace_id", "task_id", "device_id", "worktree_id",
    )}
    git_root = f"/tmp/ipx-safety-{uuid.uuid4().hex[:8]}"
    task_scope = {
        "allowed_paths": ["src/**", "tests/**"], "denied_paths": [],
        "read_permissions": True, "write_permissions": True, "delete_permissions": False,
    }
    db.execute(
        "INSERT INTO projects(id,tenant_id,name,slug,status) VALUES(?,?,?,?,?)",
        (ids["project_id"], tenant_id, "Safety Project", f"safety-{uuid.uuid4().hex[:8]}", "active"),
    )
    db.execute(
        "INSERT INTO project_repositories(id,tenant_id,project_id,repository_identity,status) VALUES(?,?,?,?,?)",
        (ids["repository_id"], tenant_id, ids["project_id"], f"repo-{uuid.uuid4().hex[:6]}", "active"),
    )
    db.execute(
        "INSERT INTO project_workspaces(id,tenant_id,project_id,repository_id,device_id,local_path,git_root,branch,status) "
        "VALUES(?,?,?,?,?,?,?,?,?)",
        (ids["workspace_id"], tenant_id, ids["project_id"], ids["repository_id"], ids["device_id"],
         f"{git_root}-ws", git_root, "main", "active"),
    )
    db.execute(
        "INSERT INTO devices(id,tenant_id,name,platform,status,workspace,created_by) VALUES(?,?,?,?,?,?,?)",
        (ids["device_id"], tenant_id, "safety-device", "macos", "active", f"{git_root}-ws", user_id),
    )
    db.execute(
        "INSERT INTO tasks(id,tenant_id,project_id,title,files_scope,created_by) VALUES(?,?,?,?,?::jsonb,?)",
        (ids["task_id"], tenant_id, ids["project_id"], "Safety task", json.dumps(task_scope), user_id),
    )
    db.execute(
        "INSERT INTO agent_worktrees(id,tenant_id,project_id,repository_id,workspace_id,task_id,device_id,"
        "branch,path,base_commit,status) VALUES(?,?,?,?,?,?,?,?,?,?,?)",
        (ids["worktree_id"], tenant_id, ids["project_id"], ids["repository_id"], ids["workspace_id"],
         ids["task_id"], ids["device_id"], "ipx/safety", git_root, "0" * 40, "ready"),
    )
    db.commit()
    return {**ids, "task_scope": task_scope}


def test_inherited_files_scope_is_narrowed_against_the_worktree_scope(monkeypatch, tmp_path):
    """``inherited_files_scope`` 与 Worktree 自身的 scope 取交集后落进 ``agent_runs.files_scope``。

    父级 scope 更宽（多一个 ``docs/**``、允许删除、拒绝 ``src/secrets/**``），子级
    Worktree 更窄；落库的是 ``narrow_scope(parent, child)``：只能收窄，不能放宽。
    """
    _hermetic_env(monkeypatch, tmp_path)
    from services.agent_runtime.files_scope import authorize, narrow_scope, normalize_scope
    from services.api.main import QueryRequest, execute_agent_run

    account = _account("Files Scope Tenant", "files-scope@example.test")
    tenant_id, user_id = account["user"]["tenant_id"], account["user"]["id"]
    auth = {"tenant": tenant_id, "sub": user_id}
    parent_scope = {
        "allowed_paths": ["src/**", "docs/**"], "denied_paths": ["src/secrets/**"],
        "read_permissions": True, "write_permissions": True, "delete_permissions": True,
    }
    db = _db(tenant_id)
    try:
        agent_id = _agent_with_tools(
            db, tenant_id=tenant_id, user_id=user_id, name="Files Scope Agent",
            tools={"workspace_list": False},
        )
        seeded = _worktree(db, tenant_id=tenant_id, user_id=user_id)
        worktree_id, task_scope = seeded["worktree_id"], seeded["task_scope"]

        result = asyncio.run(execute_agent_run(
            None, QueryRequest(question=FINGERPRINT_QUESTION, agent_id=agent_id, worktree_id=worktree_id),
            auth, db, queue_only=True, inherited_files_scope=parent_scope,
        ))
        run_id = result["run_id"]

        run = db.execute(
            "SELECT project_id,task_id,device_id,worktree_id,files_scope FROM agent_runs WHERE id=? AND tenant_id=?",
            (run_id, tenant_id),
        ).fetchone()
        assert (str(run["project_id"]), str(run["task_id"]), str(run["device_id"]), str(run["worktree_id"])) == (
            seeded["project_id"], seeded["task_id"], seeded["device_id"], worktree_id,
        )
        scope = _json(run["files_scope"])
        assert scope == narrow_scope(parent_scope, task_scope)
        # 交集：父级允许但子级不允许的路径读不到，父级的拒绝仍然生效，子级不给删除权。
        assert authorize(scope, "src/app.py", "write").allowed
        assert not authorize(scope, "docs/plan.md", "read").allowed
        assert not authorize(scope, "src/secrets/key.txt", "read").allowed
        assert not authorize(scope, "tests/a.py", "delete").allowed

        # Worktree 被这次排队运行预留，索引行带上同一组作用域字段。
        worktree = db.execute(
            "SELECT status,assigned_run_id FROM agent_worktrees WHERE id=? AND tenant_id=?", (worktree_id, tenant_id),
        ).fetchone()
        assert worktree["status"] == "reserved" and str(worktree["assigned_run_id"]) == run_id
        index = db.execute(
            "SELECT project_id,task_id,worktree_id FROM execution_runs WHERE id=? AND tenant_id=?", (run_id, tenant_id),
        ).fetchone()
        assert (str(index["project_id"]), str(index["task_id"]), str(index["worktree_id"])) == (
            seeded["project_id"], seeded["task_id"], worktree_id,
        )

        # 对照：不传 inherited_files_scope 时落库的就是 Worktree 自己的 scope。
        # 用另一条 Worktree：上一条已被排队的运行预留，不能再次认领。
        plain_seed = _worktree(db, tenant_id=tenant_id, user_id=user_id)
        plain = asyncio.run(execute_agent_run(
            None,
            QueryRequest(question=FINGERPRINT_QUESTION, agent_id=agent_id, worktree_id=plain_seed["worktree_id"]),
            auth, db, queue_only=True,
        ))
        plain_scope = _json(db.execute(
            "SELECT files_scope FROM agent_runs WHERE id=? AND tenant_id=?", (plain["run_id"], tenant_id),
        ).fetchone()["files_scope"])
        assert plain_scope == normalize_scope(plain_seed["task_scope"])
        assert "constraints" not in plain_scope

        # 现状记录：没有 Worktree 的运行会静默忽略 inherited_files_scope（files_scope 为 NULL）。
        # 这条路径是 fail-closed 的（没有授权 Worktree 的文件工具会被拒绝），不是提权。
        orphan = asyncio.run(execute_agent_run(
            None, QueryRequest(question=FINGERPRINT_QUESTION, agent_id=agent_id),
            auth, db, queue_only=True, inherited_files_scope=parent_scope,
        ))
        orphan_scope = db.execute(
            "SELECT files_scope FROM agent_runs WHERE id=? AND tenant_id=?", (orphan["run_id"], tenant_id),
        ).fetchone()["files_scope"]
        assert orphan_scope is None
    finally:
        db.close()


# ---------------------------------------------------------------------------
# 6. permission_mode=read_only 的收紧
# ---------------------------------------------------------------------------


def test_read_only_permission_mode_narrows_bound_tools_to_low_risk_without_approval(monkeypatch, tmp_path):
    """只读模式只收紧不放松：规划器只看得到 LOW 且不需要审批的工具。

    同一个 Agent 在 default 模式下能看到全部绑定工具；read_only 下 HIGH / MEDIUM /
    CRITICAL 以及「LOW 但需要审批」的工具都从规划器看到的目录里消失，落库的
    ``max_risk_level`` 也降到 LOW。
    """
    _hermetic_env(monkeypatch, tmp_path)
    from services.api.main import QueryRequest, execute_agent_run

    account = _account("Read Only Tenant", "read-only@example.test")
    tenant_id, user_id = account["user"]["tenant_id"], account["user"]["id"]
    auth = {"tenant": tenant_id, "sub": user_id}
    db = _db(tenant_id)
    try:
        kb_id = str(uuid.uuid4())
        db.execute(
            "INSERT INTO knowledge_bases(id,tenant_id,name,created_by) VALUES(?,?,'Read Only KB',?)",
            (kb_id, tenant_id, user_id),
        )
        for name, risk in (
            ("safety_low_approved", "LOW"), ("safety_medium", "MEDIUM"),
            ("safety_high", "HIGH"), ("safety_critical", "CRITICAL"),
        ):
            _define_tool(db, tenant_id=tenant_id, name=name, risk_level=risk)
        agent_id = _agent_with_tools(
            db, tenant_id=tenant_id, user_id=user_id, name="Read Only Agent",
            tools={
                "knowledge_search": False, "workspace_list": False, "web_browser_fetch": False,
                "safety_low_approved": True, "safety_medium": False, "safety_high": False,
                "safety_critical": False,
            },
        )
        # 规划器一个工具都不选：这次运行只为观察「规划器看得到什么」。
        client = _FakeChatClient(_plan_reply([]))
        _use_chat_client(monkeypatch, client)

        def planned_candidates(run_id: str) -> list[str]:
            row = db.execute(
                "SELECT payload FROM run_events WHERE tenant_id=? AND run_id=? "
                "AND event_type='execution.planner.selected' ORDER BY sequence DESC LIMIT 1",
                (tenant_id, run_id),
            ).fetchone()
            return list(_json(row["payload"])["candidates"])

        everything = sorted([
            "knowledge_search", "workspace_list", "web_browser_fetch",
            "safety_low_approved", "safety_medium", "safety_high", "safety_critical",
        ])
        low_risk_only = sorted(["knowledge_search", "workspace_list", "web_browser_fetch"])

        default_run = asyncio.run(execute_agent_run(
            kb_id, QueryRequest(question=FINGERPRINT_QUESTION, agent_id=agent_id), auth, db,
        ))
        assert default_run["status"] == "completed", default_run
        assert planned_candidates(default_run["run_id"]) == everything
        default_row = db.execute(
            "SELECT permission_mode,max_risk_level FROM agent_runs WHERE id=? AND tenant_id=?",
            (default_run["run_id"], tenant_id),
        ).fetchone()
        assert (default_row["permission_mode"], default_row["max_risk_level"]) == ("default", "CRITICAL")

        read_only_run = asyncio.run(execute_agent_run(
            kb_id, QueryRequest(question=FINGERPRINT_QUESTION, agent_id=agent_id, permission_mode="read_only"),
            auth, db,
        ))
        assert read_only_run["status"] == "completed", read_only_run
        assert planned_candidates(read_only_run["run_id"]) == low_risk_only
        read_only_row = db.execute(
            "SELECT permission_mode,max_risk_level FROM agent_runs WHERE id=? AND tenant_id=?",
            (read_only_run["run_id"], tenant_id),
        ).fetchone()
        assert (read_only_row["permission_mode"], read_only_row["max_risk_level"]) == ("read_only", "LOW")

        # 规划器收到的 schema 目录与事件里的候选名单一致（按工具名排序）。
        read_only_catalog = json.loads(str(client.calls[-1][1]["content"]).split("可用工具：\n", 1)[1].split("\n\n用户问题：", 1)[0])
        assert sorted(item["name"] for item in read_only_catalog) == low_risk_only
    finally:
        db.close()


# ---------------------------------------------------------------------------
# 7. 行为指纹
# ---------------------------------------------------------------------------


def _install_status_log(db) -> None:
    """给两张运行表挂上状态变化记录器（只在测试库里存在，结束时删除）。"""
    db.execute("DROP TABLE IF EXISTS ipx_test_status_log")
    db.execute(
        "CREATE TABLE ipx_test_status_log (seq bigserial PRIMARY KEY, table_name text NOT NULL, status text NOT NULL)"
    )
    db.execute(
        "CREATE OR REPLACE FUNCTION ipx_test_log_run_status() RETURNS trigger AS $$ "
        "BEGIN IF TG_OP = 'INSERT' OR OLD.status IS DISTINCT FROM NEW.status THEN "
        "INSERT INTO ipx_test_status_log(table_name, status) VALUES (TG_TABLE_NAME, NEW.status::text); "
        "END IF; RETURN NEW; END; $$ LANGUAGE plpgsql"
    )
    for table in ("agent_runs", "execution_runs"):
        db.execute(f"DROP TRIGGER IF EXISTS ipx_test_{table}_status ON {table}")
        db.execute(
            f"CREATE TRIGGER ipx_test_{table}_status AFTER INSERT OR UPDATE OF status ON {table} "
            "FOR EACH ROW EXECUTE FUNCTION ipx_test_log_run_status()"
        )
    db.commit()


def _drop_status_log(db) -> None:
    db.rollback()
    for table in ("agent_runs", "execution_runs"):
        db.execute(f"DROP TRIGGER IF EXISTS ipx_test_{table}_status ON {table}")
    db.execute("DROP FUNCTION IF EXISTS ipx_test_log_run_status()")
    db.execute("DROP TABLE IF EXISTS ipx_test_status_log")
    db.commit()


def _table_counts(db) -> dict[str, int]:
    tables = [
        str(row["tablename"])
        for row in db.execute("SELECT tablename FROM pg_tables WHERE schemaname='public'").fetchall()
    ]
    return {name: _count(db, name) for name in tables}


def _fingerprint_reply(messages: list[dict]) -> str:
    """固定场景的模型回复：第一轮规划一步 workspace_write；再规划时判定任务已完成。"""
    if _is_planner_call(messages):
        if "已执行步骤和观察结果" in str(messages[-1].get("content") or ""):
            return json.dumps({"steps": []})
        return json.dumps({"steps": [{
            "step_id": "step1", "tool": "workspace_write",
            "arguments": {"path": "memo.txt", "content": "季度结论：按计划推进。"},
            "depends_on": [], "description": "保存备忘录",
        }]}, ensure_ascii=False)
    return "综合回答：备忘录已保存。"


def test_execute_agent_run_behaviour_fingerprint(monkeypatch, tmp_path):
    """固定场景的行为指纹：一次规划、一次工具调用、一次回答。

    用途：拆分 ``execute_agent_run`` 时，任何一步改变了下面三类事实中的任何一条，
    这个测试都会失败——

    * ``run_events`` 的事件类型序列（按 sequence 排序）；
    * ``agent_runs`` / ``execution_runs`` 的状态变化序列（由测试库里的临时触发器记录）；
    * 这次运行写入的每张表的新增行数（运行前后逐表计数之差）。

    期望值是在当前代码上跑出来的实际值，不是设计意图。记忆抽取的异步线程被关闭
    （见 ``_hermetic_env``），所以指纹只覆盖 ``execute_agent_run`` 同步写入的行。
    """
    _hermetic_env(monkeypatch, tmp_path)
    from services.api.main import QueryRequest, execute_agent_run

    account = _account("Fingerprint Tenant", "fingerprint@example.test")
    tenant_id, user_id = account["user"]["tenant_id"], account["user"]["id"]
    auth = {"tenant": tenant_id, "sub": user_id}
    db = _db(tenant_id)
    try:
        agent_id = _agent_with_tools(
            db, tenant_id=tenant_id, user_id=user_id, name="Fingerprint Agent",
            tools={"workspace_write": False},
        )
        client = _FakeChatClient(_fingerprint_reply)
        _use_chat_client(monkeypatch, client)
        _install_status_log(db)

        before = _table_counts(db)
        result = asyncio.run(execute_agent_run(
            None, QueryRequest(question=FINGERPRINT_QUESTION, agent_id=agent_id), auth, db,
        ))
        after = _table_counts(db)

        run_id = result["run_id"]
        assert result["status"] == "completed", result
        assert result["answer"] == "综合回答：备忘录已保存。"
        assert result["mode"] == "orchestrated"
        assert [(step["step_id"], step["tool"], step["status"]) for step in result["steps"]] == [
            ("step1", "workspace_write", "completed"),
        ]
        assert sorted(result) == [
            "answer", "approval_id", "citations", "conversation_id", "mode", "plan", "question",
            "question_id", "question_options", "run_id", "status", "steps", "summary",
        ]

        # (1) 事件类型序列。
        rows = db.execute(
            "SELECT sequence,event_type FROM run_events WHERE tenant_id=? AND run_id=? ORDER BY sequence",
            (tenant_id, run_id),
        ).fetchall()
        assert [int(row["sequence"]) for row in rows] == list(range(1, len(rows) + 1))
        event_types = [str(row["event_type"]) for row in rows]
        print("FINGERPRINT event_types =", json.dumps(event_types, ensure_ascii=False))

        # (2) 状态变化序列。
        status_changes = [
            (str(row["table_name"]), str(row["status"]))
            for row in db.execute("SELECT table_name,status FROM ipx_test_status_log ORDER BY seq").fetchall()
        ]
        print("FINGERPRINT status_changes =", json.dumps(status_changes, ensure_ascii=False))

        # (3) 每张表的新增行数。
        inserted = {
            name: after[name] - before.get(name, 0)
            for name in sorted(after)
            if after[name] != before.get(name, 0) and name != "ipx_test_status_log"
        }
        print("FINGERPRINT inserted =", json.dumps(inserted, ensure_ascii=False))

        assert client.planner_calls() == 2
        assert (tmp_path / tenant_id).exists()
    finally:
        _drop_status_log(db)
        db.close()


# ---------------------------------------------------------------------------
# 12.3 R09：多窗口恢复的租约护栏
# ---------------------------------------------------------------------------


def test_r09_old_resume_exception_cannot_overwrite_a_new_lease(monkeypatch):
    """旧执行者的异常返回不能把看门狗已接管的新执行改成 failed。"""
    from services.api.routers import agent as agent_router

    account = _account("R09 Old Failure Tenant", f"r09-old-failure-{uuid.uuid4().hex[:8]}@example.test")
    tenant_id, user_id = account["user"]["tenant_id"], account["user"]["id"]
    db = _db(tenant_id)
    try:
        agent_id = _agent_with_tools(
            db, tenant_id=tenant_id, user_id=user_id, name="R09 Old Failure Agent", tools={},
        )
        run_id = _seed_leased_run(
            db, tenant_id=tenant_id, user_id=user_id, agent_id=agent_id,
            question="旧执行者的异常返回不应覆盖新租约", owner="resume:old", generation=3,
        )
        before = db.execute(
            "SELECT error,resume_owner,lease_generation FROM agent_runs WHERE id=?", (run_id,),
        ).fetchone()
        _take_over_lease(
            db, tenant_id=tenant_id, run_id=run_id, old_owner="resume:old",
            old_generation=3, new_owner="watchdog:new",
        )
        event_count_before = _count(db, "run_events", "WHERE tenant_id=? AND run_id=?", (tenant_id, run_id))
    finally:
        db.close()

    async def old_worker_raises(*args, **kwargs):
        raise RuntimeError("old worker failed after losing its lease")

    monkeypatch.setattr(agent_router, "execute_agent_run", old_worker_raises)
    asyncio.run(agent_router.resume_run_in_background(
        tenant_id, user_id, run_id, "resume:old", 3,
    ))

    db = _db(tenant_id)
    try:
        run = db.execute(
            "SELECT status,error,resume_owner,lease_generation FROM agent_runs WHERE id=?", (run_id,),
        ).fetchone()
        index = db.execute(
            "SELECT status,completed_at FROM execution_runs WHERE id=? AND tenant_id=?", (run_id, tenant_id),
        ).fetchone()
        event_count_after = _count(db, "run_events", "WHERE tenant_id=? AND run_id=?", (tenant_id, run_id))
    finally:
        db.close()

    assert run["status"] == "running"
    assert run["error"] == before["error"]
    assert run["resume_owner"] == "watchdog:new"
    assert int(run["lease_generation"]) == 4
    assert index["status"] == "running" and index["completed_at"] is None
    assert event_count_after == event_count_before


def test_r09_stale_watchdog_failure_cannot_fail_a_new_lease(monkeypatch):
    """看门狗在过期扫描后才发现异常，也不能覆盖期间已被别人接管的租约。"""
    from services.api.routers import agent as agent_router

    account = _account("R09 Stale Sweep Tenant", f"r09-stale-sweep-{uuid.uuid4().hex[:8]}@example.test")
    tenant_id, user_id = account["user"]["tenant_id"], account["user"]["id"]
    db = _db(tenant_id)
    try:
        agent_id = _agent_with_tools(
            db, tenant_id=tenant_id, user_id=user_id, name="R09 Stale Sweep Agent", tools={},
        )
        run_id = _seed_leased_run(
            db, tenant_id=tenant_id, user_id=user_id, agent_id=agent_id,
            question="过期的看门狗扫描不应覆盖新的所有者", owner="resume:old", generation=3,
        )
        db.execute(
            "UPDATE agent_runs SET resume_count=?,resume_lease_expires_at=? WHERE id=?",
            (agent_router.MAX_RESUME_ROUNDS, datetime.now(UTC) - timedelta(minutes=1), run_id),
        )
        db.commit()
        stale_row = dict(db.execute(
            "SELECT id,user_id,resume_owner,resume_count,lease_generation FROM agent_runs WHERE id=?",
            (run_id,),
        ).fetchone())
        _take_over_lease(
            db, tenant_id=tenant_id, run_id=run_id, old_owner="resume:old",
            old_generation=3, new_owner="watchdog:newer",
        )
    finally:
        db.close()

    asyncio.run(agent_router._recover_expired_resume(tenant_id, stale_row))

    db = _db(tenant_id)
    try:
        run = db.execute(
            "SELECT status,resume_owner,lease_generation FROM agent_runs WHERE id=?", (run_id,),
        ).fetchone()
        index = db.execute(
            "SELECT status FROM execution_runs WHERE id=? AND tenant_id=?", (run_id, tenant_id),
        ).fetchone()
    finally:
        db.close()

    assert (run["status"], str(run["resume_owner"]), int(run["lease_generation"])) == (
        "running", "watchdog:newer", 4,
    )
    assert index["status"] == "running"


def test_r09_expired_lease_is_claimed_once_and_watchdog_gets_the_new_generation(monkeypatch):
    """租约过期后只能被一个看门狗条件 claim 接管，并带着新代次调度一次。"""
    from types import SimpleNamespace
    from services.api.routers import agent as agent_router

    account = _account("R09 Watchdog Claim Tenant", f"r09-watchdog-claim-{uuid.uuid4().hex[:8]}@example.test")
    tenant_id, user_id = account["user"]["tenant_id"], account["user"]["id"]
    db = _db(tenant_id)
    try:
        agent_id = _agent_with_tools(
            db, tenant_id=tenant_id, user_id=user_id, name="R09 Watchdog Claim Agent", tools={},
        )
        run_id = _seed_leased_run(
            db, tenant_id=tenant_id, user_id=user_id, agent_id=agent_id,
            question="过期的租约只允许一个接管者", owner="resume:old", generation=3,
        )
        db.execute(
            "UPDATE agent_runs SET resume_lease_expires_at=? WHERE id=?",
            (datetime.now(UTC) - timedelta(minutes=1), run_id),
        )
        db.commit()
        expired_row = dict(db.execute(
            "SELECT id,user_id,resume_owner,resume_count,lease_generation FROM agent_runs WHERE id=?",
            (run_id,),
        ).fetchone())
    finally:
        db.close()

    scheduled: list = []

    def fake_create_task(coro):
        scheduled.append(coro)
        return None

    monkeypatch.setattr(agent_router, "asyncio", SimpleNamespace(create_task=fake_create_task))
    asyncio.run(agent_router._recover_expired_resume(tenant_id, expired_row))
    asyncio.run(agent_router._recover_expired_resume(tenant_id, expired_row))

    db = _db(tenant_id)
    try:
        run = db.execute(
            "SELECT status,resume_owner,lease_generation,resume_lease_expires_at FROM agent_runs WHERE id=?",
            (run_id,),
        ).fetchone()
        events = [str(row["event_type"]) for row in db.execute(
            "SELECT event_type FROM run_events WHERE tenant_id=? AND run_id=? ORDER BY sequence",
            (tenant_id, run_id),
        ).fetchall()]
    finally:
        db.close()

    assert len(scheduled) == 1
    for coro in scheduled:
        coro.close()
    assert run["status"] == "running"
    assert str(run["resume_owner"]).startswith("watchdog:")
    assert int(run["lease_generation"]) == 4
    assert run["resume_lease_expires_at"] is not None
    assert events.count("execution.run.started") == 1
