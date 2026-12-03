"""协作任务的 Agent 调用适配（docs/specs/ipx-collaboration-durable-worker）。

这里只负责「把一次子任务交给 Agent 执行」与结果整形；任务认领、租约、恢复
都在 ``services.team.dispatch_worker`` 里。拆开是为了让 Worker 的测试可以注入
假 runner，不需要启动模型。
"""
from __future__ import annotations

import logging
from typing import Any, Awaitable, Callable

from fastapi import HTTPException

from services.api import database
from services.team import CollaborationRun

logger = logging.getLogger("ipx.collaboration")

#: (agent_id, question, child_run_id) -> agent run result
#: ``child_run_id`` 为空时先创建 queued 子运行，返回带 run_id 的创建结果。
Runner = Callable[[str, str, str | None], Awaitable[dict[str, Any]]]

SUMMARY_CHARS = 600
ERROR_CHARS = 1000


async def run_agent(tenant_id: str, user_id: str, agent_id: str, question: str,
                    child_run_id: str | None) -> dict[str, Any]:
    """调用 Agent 已配置的模型、工具与审批策略。

    ``child_run_id`` 为空时只创建子运行（queued），让 Worker 先持久化 ID；
    非空时在同一个子运行上继续执行，避免重启后重复创建。
    """
    from services.api.routers.agent import execute_agent_run
    from services.api.routers.models import QueryRequest

    db = database.connect(tenant_id)
    try:
        body = QueryRequest(question=question, agent_id=agent_id)
        auth = {"tenant": tenant_id, "sub": user_id}
        if child_run_id:
            return await execute_agent_run(None, body, auth, db, existing_run_id=child_run_id)
        return await execute_agent_run(None, body, auth, db, queue_only=True)
    finally:
        db.close()


def build_question(run: CollaborationRun, task: Any) -> str:
    """把目标、子任务和依赖结果拼成 Agent 的输入。"""
    lines = [run.objective, "", f"当前子任务：{task.spec.title}"]
    summaries = []
    for dependency in task.spec.depends_on:
        dep = run.tasks.get(dependency)
        if dep is None:
            continue
        summary = summarize(dep.result)
        if summary:
            summaries.append(f"- {dependency}: {summary}")
    if summaries:
        lines.append("依赖任务结果：")
        lines.extend(summaries)
    return "\n".join(lines)


def summarize(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, dict):
        for key in ("answer", "summary"):
            text = value.get(key)
            if isinstance(text, str) and text.strip():
                return text.strip()[:SUMMARY_CHARS]
    return str(value).strip()[:SUMMARY_CHARS]


def completed_payload(result: dict[str, Any], fallback_run_id: str | None = None) -> dict[str, Any]:
    status = str(result.get("status") or "")
    if status and status != "completed":
        raise RuntimeError(f"Agent 运行未完成：{status}")
    answer = result.get("answer")
    return {
        "run_id": result.get("run_id") or fallback_run_id,
        "answer": answer if isinstance(answer, str) else ("" if answer is None else str(answer)),
    }


def error_message(error: BaseException) -> str:
    text = str(error.detail) if isinstance(error, HTTPException) else str(error)
    return (text.strip() or error.__class__.__name__)[:ERROR_CHARS]
