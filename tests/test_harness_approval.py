"""HARNESS-06: approval binding, pause/resume and exactly-once execution."""
from __future__ import annotations

import asyncio
import json
import uuid

import pytest

from services.api import database
from services.agent_runtime.approval_gate import snapshot_digest
from services.agent_runtime.execution import make_executor
from services.agent_runtime.harness_approval import (
    HARNESS_STEP_PREFIX,
    HarnessApprovalGate,
    harness_step_id,
    is_harness_step,
    verify_approval_grant,
)
from services.agent_runtime.orchestrator import PlanStep, TransientToolError

ARGUMENTS = {"path": "notes/todo.md", "content": "hello"}
STEP_ID = harness_step_id("run-1", "req-1")


@pytest.fixture()
def env(tmp_path):
    database.initialize()
    db = database.connect()
    tenant_id = str(uuid.uuid4())
    requester, approver = str(uuid.uuid4()), str(uuid.uuid4())
    agent_id, tool_id, run_id = (str(uuid.uuid4()) for _ in range(3))
    db.execute("INSERT INTO tenants(id,name,slug) VALUES(?,?,?)", (tenant_id, "t", tenant_id))
    for user_id in (requester, approver):
        db.execute(
            "INSERT INTO users(id,tenant_id,email,display_name,password_hash) VALUES(?,?,?,?,'x')",
            (user_id, tenant_id, f"{user_id}@example.test", user_id),
        )
    role_id = str(uuid.uuid4())
    db.execute("INSERT INTO roles(id,tenant_id,name) VALUES(?,?,'admin')", (role_id, tenant_id))
    for user_id in (requester, approver):
        db.execute(
            "INSERT INTO user_roles(tenant_id,user_id,role_id) VALUES(?,?,?)",
            (tenant_id, user_id, role_id),
        )
    db.execute(
        "INSERT INTO agent_definitions(id,tenant_id,name) VALUES(?,?,'Coder')",
        (agent_id, tenant_id),
    )
    db.execute(
        "INSERT INTO tool_definitions(id,tenant_id,name,version,description,input_schema_json,"
        "transport,risk_level,enabled) VALUES(?,?,'workspace_write','1.0.0','d',?,'builtin','LOW',TRUE)",
        (tool_id, tenant_id, json.dumps({
            "type": "object",
            "properties": {"path": {"type": "string"}, "content": {"type": "string"}},
            "required": ["path", "content"],
        })),
    )
    db.execute(
        "INSERT INTO agent_tool_bindings(id,tenant_id,agent_id,tool_id,enabled,requires_approval) "
        "VALUES(?,?,?,?,TRUE,TRUE)",
        (str(uuid.uuid4()), tenant_id, agent_id, tool_id),
    )
    db.execute(
        "INSERT INTO agent_runs(id,tenant_id,user_id,agent_id,question,status,answer) "
        "VALUES(?,?,?,?,?,'running','')",
        (run_id, tenant_id, requester, agent_id, "write a file"),
    )
    db.commit()
    yield {
        "db": db, "tenant": tenant_id, "requester": requester, "approver": approver,
        "agent": agent_id, "tool": tool_id, "run": run_id,
    }
    db.close()


def _identity(env) -> dict[str, str]:
    return {"user_id": env["requester"], "agent_id": env["agent"]}


def _gate(env, run_id: str | None = None, **kwargs) -> HarnessApprovalGate:
    return HarnessApprovalGate(
        env["db"], tenant_id=env["tenant"], identity=_identity(env),
        run_id=run_id or env["run"], poll_interval=0.01, **kwargs,
    )


def _start(env, gate: HarnessApprovalGate, step_id: str = STEP_ID):
    return asyncio.create_task(gate.request(
        step_id=step_id, tool_id=env["tool"], tool_name="workspace_write",
        transport="builtin", risk_level="LOW", arguments=ARGUMENTS,
    ))


def _approval_for(env, step_id: str = STEP_ID):
    return env["db"].execute(
        "SELECT a.* FROM tool_approvals a JOIN tool_executions e ON e.id=a.execution_id "
        "WHERE a.tenant_id=? AND e.run_id=? AND e.step_id=?",
        (env["tenant"], env["run"], step_id),
    ).fetchone()


def _run_status(env) -> str:
    return str(env["db"].execute(
        "SELECT status FROM agent_runs WHERE id=? AND tenant_id=?", (env["run"], env["tenant"]),
    ).fetchone()["status"])


def test_harness_step_identity_is_stable_and_scoped():
    assert is_harness_step(STEP_ID)
    assert STEP_ID.startswith(HARNESS_STEP_PREFIX)
    assert STEP_ID == harness_step_id("run-1", "req-1")
    assert STEP_ID != harness_step_id("run-2", "req-1")
    assert not is_harness_step("step-1")


def test_approved_request_resumes_the_same_run(env):
    async def scenario():
        gate = _gate(env, wait_seconds=5)
        task = _start(env, gate)
        await asyncio.sleep(0.15)
        assert _run_status(env) == "waiting_approval"
        approval = _approval_for(env)
        assert approval is not None and approval["status"] == "pending"

        env["db"].execute(
            "UPDATE tool_approvals SET status='approved' WHERE id=?", (approval["id"],),
        )
        env["db"].commit()
        return await asyncio.wait_for(task, timeout=3)

    outcome = asyncio.run(scenario())
    assert outcome.granted is True
    assert outcome.approval_id
    assert _run_status(env) == "running"


def test_rejected_request_never_executes_and_run_continues(env):
    async def scenario():
        gate = _gate(env, wait_seconds=5)
        task = _start(env, gate)
        await asyncio.sleep(0.15)
        approval = _approval_for(env)
        env["db"].execute(
            "UPDATE tool_approvals SET status='rejected' WHERE id=?", (approval["id"],),
        )
        env["db"].commit()
        return await asyncio.wait_for(task, timeout=3)

    outcome = asyncio.run(scenario())
    assert outcome.granted is False
    assert outcome.code == "tool_proxy.approval_rejected"
    assert _run_status(env) == "running"


def test_wait_timeout_expires_the_pending_approval(env):
    async def scenario():
        gate = _gate(env, wait_seconds=1)
        return await asyncio.wait_for(_start(env, gate), timeout=5)

    outcome = asyncio.run(scenario())
    assert outcome.granted is False
    assert outcome.code == "tool_proxy.approval_timeout"
    assert _approval_for(env)["status"] == "expired"
    assert _run_status(env) == "running"


def test_cancel_race_invalidates_the_authorization(env):
    async def scenario():
        gate = _gate(env, wait_seconds=5)
        task = _start(env, gate)
        await asyncio.sleep(0.15)
        approval = _approval_for(env)
        env["db"].execute("UPDATE agent_runs SET status='cancelled' WHERE id=?", (env["run"],))
        env["db"].execute(
            "UPDATE tool_approvals SET status='expired' WHERE id=?", (approval["id"],),
        )
        env["db"].commit()
        return await asyncio.wait_for(task, timeout=3)

    outcome = asyncio.run(scenario())
    assert outcome.granted is False
    assert outcome.code == "tool_proxy.run_cancelled"


def test_binding_mismatch_is_refused_even_after_approval(env):
    async def scenario():
        gate = _gate(env, wait_seconds=5)
        task = _start(env, gate)
        await asyncio.sleep(0.15)
        approval = _approval_for(env)
        env["db"].execute(
            "UPDATE tool_approvals SET status='approved' WHERE id=?", (approval["id"],),
        )
        env["db"].execute(
            "UPDATE tool_approvals SET arguments_sha256=? WHERE id=?",
            ("0" * 64, approval["id"]),
        )
        env["db"].commit()
        return await asyncio.wait_for(task, timeout=3)

    outcome = asyncio.run(scenario())
    assert outcome.granted is False
    assert outcome.code == "tool_proxy.approval_binding_mismatch"


def test_grant_binds_run_step_tool_and_arguments(env):
    async def scenario():
        gate = _gate(env, wait_seconds=5)
        task = _start(env, gate)
        await asyncio.sleep(0.15)
        approval = _approval_for(env)
        env["db"].execute(
            "UPDATE tool_approvals SET status='approved' WHERE id=?", (approval["id"],),
        )
        env["db"].commit()
        return await asyncio.wait_for(task, timeout=3)

    outcome = asyncio.run(scenario())
    grant = {"approval_id": outcome.approval_id, "step_id": STEP_ID}
    common = {
        "tenant_id": env["tenant"], "step_id": STEP_ID, "tool_name": "workspace_write",
        "tool_id": env["tool"], "identity": _identity(env), "arguments": ARGUMENTS,
    }
    assert verify_approval_grant(env["db"], grant, run_id=env["run"], **common) is True
    assert verify_approval_grant(env["db"], grant, run_id=str(uuid.uuid4()), **common) is False
    assert verify_approval_grant(
        env["db"], grant, run_id=env["run"], **{**common, "arguments": {"path": "x", "content": "y"}},
    ) is False
    assert verify_approval_grant(
        env["db"], grant, run_id=env["run"], **{**common, "step_id": "harness:other"},
    ) is False
    # Cancellation after approval but before dispatch revokes the grant.
    env["db"].execute("UPDATE agent_runs SET status='cancelled' WHERE id=?", (env["run"],))
    env["db"].commit()
    assert verify_approval_grant(env["db"], grant, run_id=env["run"], **common) is False


def test_executor_requires_a_matching_grant(env):
    calls: list[dict] = []

    def handler(tool_name, arguments, db=None):
        calls.append(arguments)
        return {"path": arguments["path"], "bytes": len(arguments["content"])}

    executor = make_executor(
        env["db"], env["tenant"], _identity(env), "secret", env["run"], handler,
        approval_grant=None,
    )
    step = PlanStep(step_id=STEP_ID, tool="workspace_write", arguments=ARGUMENTS)
    with pytest.raises(TransientToolError) as error:
        asyncio.run(executor(step, ARGUMENTS))
    assert error.value.reason == "approval_required"
    assert calls == []

    async def approved():
        gate = _gate(env, wait_seconds=5)
        task = _start(env, gate)
        await asyncio.sleep(0.15)
        approval = _approval_for(env)
        env["db"].execute("UPDATE tool_approvals SET status='approved' WHERE id=?", (approval["id"],))
        env["db"].commit()
        return await asyncio.wait_for(task, timeout=3)

    outcome = asyncio.run(approved())
    granted = make_executor(
        env["db"], env["tenant"], _identity(env), "secret", env["run"], handler,
        approval_grant={"approval_id": outcome.approval_id, "step_id": STEP_ID},
    )
    result = asyncio.run(granted(step, ARGUMENTS))
    assert result["path"] == "notes/todo.md"
    assert calls == [ARGUMENTS]


def test_decision_endpoint_records_only_and_never_resumes(env):
    from fastapi import BackgroundTasks

    from services.api.routers.agent import decide_tool_approval
    from services.api.routers.models import ToolApprovalDecisionRequest

    async def scenario():
        gate = _gate(env, wait_seconds=5)
        task = _start(env, gate)
        await asyncio.sleep(0.15)
        approval = _approval_for(env)
        response = await decide_tool_approval(
            approval["id"],
            ToolApprovalDecisionRequest(decision="approved"),
            BackgroundTasks(),
            {"sub": env["approver"], "tenant": env["tenant"]},
            env["db"],
        )
        assert response["status"] == "approved"
        assert response["pending_execution"] is True
        # The decision endpoint must not execute the write or hand the Run to a
        # resume worker: the blocked broker owns both transitions.
        assert _run_status(env) == "waiting_approval"
        outcome = await asyncio.wait_for(task, timeout=3)
        return response, outcome

    response, outcome = asyncio.run(scenario())
    assert outcome.granted is True
    assert outcome.approval_id == response["approval_id"]
    assert _run_status(env) == "running"


def test_same_approval_cannot_authorize_a_second_dispatch(env):
    from services.agent_runtime.durable import durable_executor

    calls: list[str] = []

    def handler(tool_name, arguments, db=None):
        calls.append(tool_name)
        return {"ok": True}

    async def approved():
        gate = _gate(env, wait_seconds=5)
        task = _start(env, gate)
        await asyncio.sleep(0.15)
        approval = _approval_for(env)
        env["db"].execute("UPDATE tool_approvals SET status='approved' WHERE id=?", (approval["id"],))
        env["db"].commit()
        return await asyncio.wait_for(task, timeout=3)

    outcome = asyncio.run(approved())
    step = PlanStep(step_id=STEP_ID, tool="workspace_write", arguments=ARGUMENTS)
    executor = make_executor(
        env["db"], env["tenant"], _identity(env), "secret", env["run"], handler,
        approval_grant={"approval_id": outcome.approval_id, "step_id": STEP_ID},
    )
    durable = durable_executor(env["db"], env["tenant"], env["run"], executor)

    async def twice():
        first = await durable(step, ARGUMENTS)
        second = await durable(step, ARGUMENTS)
        return first, second

    first, second = asyncio.run(twice())
    assert first == second == {"ok": True}
    assert calls == ["workspace_write"], "账本已成功的步骤不得再次执行"
