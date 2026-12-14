"""步骤执行器与恢复回放工厂（拆分方案 PR 9）。

`isolated_step_executor` 给并行步骤各开一条独立 PostgreSQL 事务，并让工具
执行被租约包装；`make_resumed_plan_runner` 在续跑时从账本回放已完成步骤。
"""
from __future__ import annotations

from typing import Any

from services.agent_runtime.durable import durable_executor, load_resumed_results
from services.agent_runtime.execution import make_executor
from services.agent_runtime.orchestrator import PlanStep
from services.agent_runtime.run.helpers import _redirect_file_tool


def make_step_executor(
    *,
    db,
    auth,
    identity: dict[str, Any],
    hmac_secret: str | None,
    run_id: str,
    bound_tools: list[dict[str, Any]],
    builtin_handler,
    streaming_builtin_handler,
    on_event,
    mode: str,
    plugins,
    question_handler,
    delegate_handler,
    hooks,
    tool_budget: dict[str, int],
    execution_context: dict[str, Any],
    lease,
):
    async def isolated_step_executor(step: PlanStep, arguments: dict[str, Any]):
        """Give each parallel step an independent PostgreSQL transaction."""
        from services.api.database import connect

        # 占位符到这一步才变成真实路径，工具与参数的匹配要在这里再核一次。
        _redirect_file_tool(step, arguments, {str(tool.get("name")) for tool in bound_tools})
        step_db = connect(str(auth["tenant"]))
        try:
            delegate = make_executor(
                step_db, auth["tenant"], identity, hmac_secret, run_id,
                streaming_builtin_handler if on_event is not None else builtin_handler,
                permission_mode=mode,
                plugins=plugins,
                question_handler=question_handler,
                delegate_handler=delegate_handler,
                hooks=hooks,
                call_counter=tool_budget,
                execution_context=execution_context,
            )
            durable = durable_executor(step_db, auth["tenant"], run_id, delegate)
            # 工具调用期间没有事件边界：用心跳把“主循环还活着”持续告诉看门狗。
            executor = lease.wrap(durable)
            return await executor(step, arguments)
        finally:
            # Closing rolls back only this step's uncommitted SQL. Durable
            # claims and completed tool records commit at their own boundaries.
            step_db.close()

    return isolated_step_executor


def make_resumed_plan_runner(*, db, auth, run_id: str, resume: bool, execute_plan_fn):
    # 续跑：已完成的步骤直接从账本回放，不再调用工具（否则批准过的那一步会
    # 再次触发审批，幂等账本也会把重复派发拦成 UNCERTAIN）。
    replayed = load_resumed_results(db, auth["tenant"], run_id) if resume else {}
    if not replayed:
        return execute_plan_fn

    async def _resumed_plan_runner(plan_to_run, step_executor, **kwargs):
        return await execute_plan_fn(plan_to_run, step_executor, replayed=replayed, **kwargs)

    return _resumed_plan_runner
