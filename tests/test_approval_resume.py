from __future__ import annotations

import asyncio
import json
import uuid
from datetime import UTC, datetime, timedelta


def test_resumed_plan_replays_completed_steps():
    """恢复的步骤从账本回放，依赖它的步骤仍然拿到正确的参数。"""
    from services.agent_runtime.orchestrator import Plan, PlanStep, execute_plan

    seen: dict[str, dict] = {}

    async def executor(step, arguments):
        seen[step.tool] = arguments
        return {"ok": True}

    plan = Plan(question="resume", steps=[
        PlanStep(step_id="step1", tool="first", arguments={}),
        PlanStep(
            step_id="step2", tool="second",
            arguments={"n": "{{step1.value}}"}, depends_on=["step1"],
        ),
        PlanStep(step_id="step3", tool="third", arguments={}),
    ])

    outcomes = asyncio.run(execute_plan(plan, executor, replayed={"step1": {"value": 3}}))

    assert "first" not in seen, "已完成的步骤不能再调用一次"
    assert seen["second"]["n"] == 3
    assert outcomes[0].status == "completed"
    assert outcomes[0].result == {"value": 3}
    assert all(outcome.status == "completed" for outcome in outcomes)


def test_failed_step_keeps_the_same_shape_on_the_resume_path():
    """恢复路径与一次跑完必须同形：独立步骤继续，依赖失败步骤的步骤跳过。"""
    from services.agent_runtime.orchestrator import Plan, PlanStep, execute_plan

    calls: list[str] = []

    async def executor(step, arguments):
        calls.append(step.tool)
        if step.tool == "local_read_file":
            raise RuntimeError("boom")
        return {"ok": True}

    plan = Plan(question="failures", steps=[
        # 用已知的只读工具代表“确定失败”：未知工具失败会被保守地记为
        # uncertain（副作用可能已发生），那属于另一条安全语义。
        PlanStep(step_id="step1", tool="local_read_file", arguments={}, max_attempts=1),
        PlanStep(step_id="step2", tool="independent", arguments={}),
        PlanStep(
            step_id="step3", tool="dependent",
            arguments={"v": "{{step2.ok}}"}, depends_on=["step2"],
        ),
        PlanStep(
            step_id="step4", tool="after_failure",
            arguments={"x": "{{step1.any}}"}, depends_on=["step1"],
        ),
    ])

    first = asyncio.run(execute_plan(plan, executor))
    assert [outcome.status for outcome in first] == ["failed", "completed", "completed", "skipped"]
    assert sorted(calls) == ["dependent", "independent", "local_read_file"]

    calls.clear()
    # 恢复：独立步骤从账本回放，失败步骤（不在账本里）重跑，依赖关系不变。
    resumed = asyncio.run(execute_plan(plan, executor, replayed={"step2": {"ok": True}}))
    assert [outcome.status for outcome in resumed] == ["failed", "completed", "completed", "skipped"]
    assert sorted(calls) == ["dependent", "local_read_file"]


def test_approval_completion_hands_control_back_to_the_run(tmp_path, monkeypatch):
    """批准后步骤与账本都写回，但运行不会被审批活动直接收尾。"""
    from services.api import database
    from services.agent_runtime.approval_gate import snapshot_digest
    from services.approval_workflow.activities import finish_approval

    database.initialize()
    tenant_id, requester, approver = (str(uuid.uuid4()) for _ in range(3))
    kb_id, doc_id = (str(uuid.uuid4()) for _ in range(2))
    run_id, execution_id, approval_id = (str(uuid.uuid4()) for _ in range(3))
    db = database.connect()
    try:
        db.execute("INSERT INTO tenants(id,name,slug) VALUES(?,?,?)", (tenant_id, "Tenant", tenant_id))
        database.set_tenant_context(db, tenant_id)
        for user in (requester, approver):
            db.execute(
                "INSERT INTO users(id,tenant_id,email,display_name,password_hash) VALUES(?,?,?,?, 'hash')",
                (user, tenant_id, f"{user}@example.test", user),
            )
        db.execute(
            "INSERT INTO knowledge_bases(id,tenant_id,name,created_by) VALUES(?,?,?,?)",
            (kb_id, tenant_id, "Knowledge", requester),
        )
        db.execute(
            "INSERT INTO documents(id,tenant_id,knowledge_base_id,filename,media_type,content,byte_size,status,created_by) "
            "VALUES(?,?,?,'policy.txt','text/plain','Annual leave is twenty days.',28,'indexed',?)",
            (doc_id, tenant_id, kb_id, requester),
        )
        agent_id = database.seed_agent_platform(db, tenant_id, requester)
        tool_id = db.execute(
            "SELECT id FROM tool_definitions WHERE tenant_id=? AND name='knowledge_search'", (tenant_id,)
        ).fetchone()["id"]
        arguments = {"knowledge_base_id": kb_id, "query": "annual leave days"}
        digest = snapshot_digest(tenant_id, requester, agent_id, tool_id, "knowledge_search", arguments)

        db.execute(
            "INSERT INTO agent_runs(id,tenant_id,user_id,agent_id,question,status,answer) "
            "VALUES(?,?,?,?,?,'waiting_approval','')",
            (run_id, tenant_id, requester, agent_id, "问一下年假"),
        )
        db.execute(
            "INSERT INTO agent_run_steps(id,tenant_id,run_id,step_index,step_id,tool_name,status,arguments_json) "
            "VALUES(?,?,?,1,'step1','knowledge_search','waiting_approval',?)",
            (str(uuid.uuid4()), tenant_id, run_id, json.dumps(arguments)),
        )
        db.execute(
            "INSERT INTO tool_executions(id,tenant_id,agent_id,tool_id,requested_by,run_id,step_id,tool_name,status,arguments_json) "
            "VALUES(?,?,?,?,?,?,'step1','knowledge_search','waiting_approval',?)",
            (execution_id, tenant_id, agent_id, tool_id, requester, run_id, json.dumps(arguments)),
        )
        db.execute(
            "INSERT INTO tool_approvals(id,tenant_id,execution_id,requested_by,approver_user_id,expires_at,arguments_sha256) "
            "VALUES(?,?,?,?,?,?,?)",
            (
                approval_id, tenant_id, execution_id, requester, approver,
                (datetime.now(UTC) + timedelta(hours=1)).isoformat(), digest,
            ),
        )
        db.commit()
    finally:
        db.close()

    request = {
        "approval_id": approval_id, "tenant_id": tenant_id,
        "execution_id": execution_id, "arguments_sha256": digest,
    }
    assert asyncio.run(finish_approval(request, "APPROVED", approver)) == "COMPLETED"

    db = database.connect()
    try:
        run = db.execute("SELECT status,answer FROM agent_runs WHERE id=?", (run_id,)).fetchone()
        # 审批活动只完成“这一次调用”；状态切换与后续步骤属于续跑入口。
        assert run["status"] == "waiting_approval"
        assert run["answer"] == "", "批准不能把这次调用的结果当成整次运行的答案"
        step = db.execute(
            "SELECT status,result_json FROM agent_run_steps WHERE run_id=? AND step_id='step1'", (run_id,)
        ).fetchone()
        assert step["status"] == "completed"
        assert "twenty days" in step["result_json"]
        ledger = db.execute(
            "SELECT status,result_json FROM agent_tool_executions WHERE run_id=? AND tool_call_id='step1'",
            (run_id,),
        ).fetchone()
        assert ledger["status"] == "SUCCEEDED", "续跑必须能跳过已批准的这一步"
        assert "twenty days" in ledger["result_json"]
    finally:
        db.close()
