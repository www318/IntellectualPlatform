"""多 Agent 团队（v1）：Supervisor 分解目标，成员在受限子运行里执行。

三条约束与文档一致，这里做成运行时检查而不是靠调用方自觉：

1. 任务图必须是 DAG：层内并行、层间串行，成环直接拒绝；
2. 子任务只拿到依赖任务的摘要（不是全文），并且固定走 ``restricted`` 沙箱、
   委派深度 1，不继承 Supervisor 的高风险工具；
3. 任务数、并发数与墙钟时间都有硬上限，超限的任务标记 ``budget_exceeded``，
   不能静默跳过，也不能让整个团队无限跑下去。
"""
from __future__ import annotations

import asyncio
import json
import logging
import os
import time
import uuid
from typing import Any

from services.model_gateway.client import get_chat_client
from services.model_gateway.planner import _strip_json, planner_mode

logger = logging.getLogger("ipx.team")

MAX_TASKS_CEILING = 12
MAX_PARALLEL_CEILING = 4
SUMMARY_CHARS = 600
TEAM_APPROVAL_POLL_SECONDS = 0.5

SYSTEM_PROMPT = (
    "你是企业多 Agent 团队的 Supervisor。把目标拆成可以独立交给成员执行的子任务。\n"
    "规则：\n"
    "1. 只使用给定成员，不要发明新成员；\n"
    "2. 子任务之间用 depends_on 表达先后，能在同一层并行的不要串行；\n"
    "3. 每个子任务必须自包含：成员看不到原始对话，只能看到任务说明与依赖摘要；\n"
    "4. 只输出 JSON，不要解释，不要 Markdown 代码块。\n"
    '输出格式：{{"tasks":[{{"task_key":"t1","title":"简述","instruction":"完整指令",'
    '"agent":"成员名称","depends_on":[]}}]}}'
)


class TeamPlanError(ValueError):
    """Supervisor 的分解结果不合法（重复 key、未知依赖、成环）。"""


def wall_clock_seconds() -> int:
    try:
        return max(30, int(os.getenv("IPX_TEAM_WALL_CLOCK_SECONDS", "600")))
    except ValueError:
        return 600


def _roster(members: list[dict]) -> str:
    lines = []
    for member in members:
        description = (member.get("description") or "通用助手").strip()
        lines.append(f"- {member['name']}：{description}")
    return "\n".join(lines)


def _resolve_agent(item: dict, members: list[dict]) -> str:
    """成员可以按名称或 id 指定；无法解析时交给第一位成员，而不是失败。"""
    wanted = str(item.get("agent") or item.get("agent_id") or "").strip()
    by_name = {member["name"]: member["id"] for member in members}
    if wanted in by_name:
        return by_name[wanted]
    if wanted in {member["id"] for member in members}:
        return wanted
    return members[0]["id"]


def normalise_tasks(raw: Any, members: list[dict], max_tasks: int) -> list[dict[str, Any]]:
    """校验并收敛 Supervisor 的输出；不合法时抛 ``TeamPlanError``。"""
    if not members:
        raise TeamPlanError("团队没有可用的成员")
    if not isinstance(raw, list) or not raw:
        raise TeamPlanError("Supervisor 没有返回任何任务")
    tasks: list[dict[str, Any]] = []
    seen: set[str] = set()
    for index, item in enumerate(raw[:max_tasks]):
        if not isinstance(item, dict):
            raise TeamPlanError("任务必须是 JSON 对象")
        key = str(item.get("task_key") or f"t{index + 1}").strip()[:64]
        if not key:
            raise TeamPlanError("任务缺少 task_key")
        if key in seen:
            raise TeamPlanError(f"任务 key 重复：{key}")
        instruction = str(item.get("instruction") or item.get("title") or "").strip()
        if not instruction:
            raise TeamPlanError(f"任务 {key} 缺少指令")
        seen.add(key)
        tasks.append({
            "task_key": key,
            "title": str(item.get("title") or key)[:200],
            "instruction": instruction,
            "agent_id": _resolve_agent(item, members),
            "depends_on": tuple(str(dep) for dep in (item.get("depends_on") or [])),
        })
    task_levels(tasks)
    return tasks


def task_levels(tasks: list[dict[str, Any]]) -> list[list[dict[str, Any]]]:
    """按依赖分层；未知依赖、自依赖与环都视为非法计划。"""
    known = {task["task_key"] for task in tasks}
    for task in tasks:
        unknown = set(task["depends_on"]) - known
        if unknown:
            raise TeamPlanError(f"任务 {task['task_key']} 依赖未知任务：{sorted(unknown)}")
        if task["task_key"] in task["depends_on"]:
            raise TeamPlanError(f"任务 {task['task_key']} 不能依赖自己")
    resolved: set[str] = set()
    remaining = list(tasks)
    levels: list[list[dict[str, Any]]] = []
    while remaining:
        ready = [task for task in remaining if set(task["depends_on"]) <= resolved]
        if not ready:
            raise TeamPlanError("任务依赖存在环")
        levels.append(ready)
        resolved.update(task["task_key"] for task in ready)
        remaining = [task for task in remaining if task["task_key"] not in resolved]
    return levels


def plan_tasks(objective: str, members: list[dict], max_tasks: int) -> list[dict[str, Any]]:
    """优先让模型分解；模型不可用或输出不合法时退化为单任务。"""
    client = None
    if planner_mode() != "off":
        try:
            client = get_chat_client()
        except Exception:  # 模型配置异常不能阻断团队运行
            logger.warning("team planner could not load a chat client", exc_info=True)
    if client is not None:
        prompt = (
            f"团队目标：{objective}\n\n可用成员：\n{_roster(members)}\n\n"
            f"最多拆成 {max_tasks} 个子任务。"
        )
        try:
            result = client.complete(
                [{"role": "system", "content": SYSTEM_PROMPT}, {"role": "user", "content": prompt}],
                temperature=0.1, max_tokens=900,
            )
            payload = _strip_json(result.text)
            return normalise_tasks(payload.get("tasks") if isinstance(payload, dict) else payload,
                                   members, max_tasks)
        except Exception:
            logger.warning("team planner fell back to a single task", exc_info=True)
    return [{
        "task_key": "t1",
        "title": objective[:200],
        "instruction": objective,
        "agent_id": members[0]["id"],
        "depends_on": (),
    }]


def _summary(result: dict) -> str:
    answer = str(result.get("answer") or result.get("summary") or "").strip()
    return answer[:SUMMARY_CHARS]


async def _wait_for_approval_resume(
    result: dict,
    *,
    tenant_id: str,
    database,
    deadline: float,
) -> dict:
    """Wait for a paused child run to be approved and finish.

    A child's tool approval is resolved through the regular approval API,
    which resumes the same run asynchronously. Treating the interim
    ``waiting_approval`` result as a terminal failure would mark the team
    task failed while the approved child later completed unsupervised.
    """
    if str(result.get("status") or "").lower() != "waiting_approval":
        return result
    run_id = str(result.get("run_id") or "")
    if not run_id:
        return result
    terminal = {"completed", "succeeded", "failed", "cancelled", "waiting_input"}
    while time.monotonic() < deadline:
        await asyncio.sleep(TEAM_APPROVAL_POLL_SECONDS)
        probe = database.connect(tenant_id)
        try:
            row = probe.execute(
                "SELECT status,answer,error FROM agent_runs "
                "WHERE id=? AND tenant_id=?",
                (run_id, tenant_id),
            ).fetchone()
        finally:
            probe.close()
        if not row:
            continue
        status = str(row["status"] or "").lower()
        if status in terminal:
            return {
                **result,
                "status": status,
                "answer": row["answer"] or "",
                "error": row["error"] or "",
            }
    return result


async def execute_team_run(
    db,
    *,
    tenant_id: str,
    user_id: str,
    team: dict,
    knowledge_base_id: str,
    objective: str,
    members: list[dict],
    max_tasks: int | None = None,
    max_parallel: int | None = None,
    run_id: str | None = None,
    project_id: str | None = None,
    task_id: str | None = None,
    repository_id: str | None = None,
    workspace_id: str | None = None,
    worktrees: list[dict] | None = None,
    planned_tasks: list[dict] | None = None,
    validate_result=None,
    emit=None,
) -> dict[str, Any]:
    """跑完一次团队任务并返回团队运行视图。

    子运行各自开连接：请求级连接被一个 asyncio 任务占用时，其余任务仍要能
    独立提交自己的 agent_run_steps。
    """
    from services.api import database
    from services.api.audit_log import record_event
    from services.api.execution_events import ensure_execution_run
    from services.api.routers.agent import execute_agent_run
    from services.api.routers.models import QueryRequest

    limit_tasks = min(int(max_tasks or team.get("max_tasks") or 6), MAX_TASKS_CEILING)
    parallel = min(int(max_parallel or team.get("max_parallel") or 3), MAX_PARALLEL_CEILING)
    tasks = normalise_tasks(planned_tasks, members, limit_tasks) if planned_tasks is not None else plan_tasks(objective, members, limit_tasks)
    worktrees = list(worktrees or [])
    if worktrees and len(worktrees) != len(tasks):
        raise TeamPlanError("每个 Team 子任务必须绑定一个独立 Worktree")
    worktree_by_task = {
        task["task_key"]: worktrees[index]
        for index, task in enumerate(tasks)
    } if worktrees else {}

    run_id = run_id or str(uuid.uuid4())
    supervisor_run_id = str(uuid.uuid4())
    supervisor_agent = str(team.get("supervisor_agent_id") or members[0]["id"])

    def _emit(event: dict[str, Any]) -> None:
        """事件写库失败只记日志：可观测性不能阻断团队执行。"""
        if emit is None:
            return
        try:
            emit({"run_id": run_id, **event})
        except Exception:
            logger.warning("team event emit failed type=%s run_id=%s", event.get("type"), run_id, exc_info=True)

    db.execute(
        "INSERT INTO agent_team_runs(id,tenant_id,team_id,knowledge_base_id,objective,status,"
        "supervisor_run_id,created_by,project_id,task_id,repository_id,workspace_id) "
        "VALUES(?,?,?,?,?,'RUNNING',?,?,?,?,?,?)",
        (run_id, tenant_id, team["id"], knowledge_base_id, objective, supervisor_run_id, user_id,
         project_id, task_id, repository_id, workspace_id),
    )
    db.execute(
        "INSERT INTO agent_runs(id,tenant_id,user_id,agent_id,knowledge_base_id,question,status,sandbox_profile,project_id) "
        "VALUES(?,?,?,?,?,?,'running','restricted',?)",
        (supervisor_run_id, tenant_id, user_id, supervisor_agent, knowledge_base_id, objective, project_id),
    )
    for index, task in enumerate(tasks):
        worktree = worktrees[index] if worktrees else None
        db.execute(
            "INSERT INTO agent_team_tasks(id,tenant_id,team_run_id,task_key,title,instruction,agent_id,depends_on,worktree_id) "
            "VALUES(?,?,?,?,?,?,?,?::jsonb,?)",
            (str(uuid.uuid4()), tenant_id, run_id, task["task_key"], task["title"],
             task["instruction"], task["agent_id"], json.dumps(list(task["depends_on"])),
             worktree["id"] if worktree else None),
        )
    ensure_execution_run(
        db, tenant_id, supervisor_run_id, status="running", created_by=user_id,
        project_id=project_id, task_id=task_id, kind="agent",
        repository_id=repository_id, workspace_id=workspace_id,
    )
    db.commit()
    _emit({
        "type": "team_started",
        "team_id": str(team["id"]),
        "task_count": len(tasks),
        "max_parallel": parallel,
    })

    deadline = time.monotonic() + wall_clock_seconds()
    semaphore = asyncio.Semaphore(parallel)
    results: dict[str, dict] = {}
    failures: list[str] = []

    async def run_task(task: dict, dependency_summaries: dict[str, str]) -> None:
        if any(key not in results for key in task["depends_on"]):
            failures.append(task["task_key"])
            _finish_task(db, run_id, task["task_key"], "CANCELLED", error="依赖任务未通过")
            _emit({"type": "team_task_finished", "task_key": task["task_key"],
                   "title": task["title"], "status": "CANCELLED", "error": "依赖任务未通过"})
            return
        child_worktree = worktree_by_task.get(task["task_key"])
        instruction = task["instruction"]
        if dependency_summaries:
            digest = "\n".join(f"- {key}: {value}" for key, value in dependency_summaries.items())
            instruction = f"{instruction}\n\n依赖任务摘要：\n{digest}"
        # 每个任务独占一个连接：请求级连接不能同时被多个协程写。
        child_db = database.connect(tenant_id)
        try:
            async with semaphore:
                if time.monotonic() > deadline:
                    _finish_task(child_db, run_id, task["task_key"], "budget_exceeded",
                                 error="团队墙钟预算已用尽")
                    failures.append(task["task_key"])
                    _emit({
                        "type": "team_task_finished", "task_key": task["task_key"],
                        "title": task["title"], "status": "budget_exceeded",
                        "error": "团队墙钟预算已用尽",
                    })
                    return
                _start_task(child_db, run_id, task["task_key"])
                _emit({
                    "type": "team_task_started", "task_key": task["task_key"],
                    "title": task["title"], "agent_id": task["agent_id"],
                })
                auth = {"tenant": tenant_id, "sub": user_id}
                result = await execute_agent_run(
                    knowledge_base_id,
                    QueryRequest(question=instruction[:2000], agent_id=task["agent_id"],
                                 project_id=project_id, task_id=task_id,
                                 repository_id=repository_id, workspace_id=workspace_id,
                                 device_id=child_worktree["device_id"] if child_worktree else None,
                                 worktree_id=child_worktree["id"] if child_worktree else None,
                                 # A Worktree-scoped child writes inside the Files Scope the
                                 # user confirmed with the plan; the server authorizes every
                                 # path and records the decision, so no second human approval
                                 # is requested per file. Unscoped team runs keep the default
                                 # approval gate.
                                 permission_mode="auto" if child_worktree else "default"),
                    auth,
                    child_db,
                    parent_run_id=supervisor_run_id,
                    delegation_depth=1,
                    sandbox_profile="restricted",
                )
                result = await _wait_for_approval_resume(
                    result,
                    tenant_id=tenant_id,
                    database=database,
                    deadline=deadline,
                )
            task_status = str(result.get("status") or "").lower()
            if task_status not in {"completed", "succeeded"}:
                state = "CANCELLED" if task_status == "cancelled" else "FAILED"
                message = str(result.get("error") or f"子运行未完成 ({task_status or 'unknown'})")
                failures.append(task["task_key"])
            else:
                state, message = "SUCCEEDED", ""
                if validate_result:
                    try:
                        validate_result(child_db, task, result)
                    except ValueError as error:
                        state, message = "FAILED", str(error)
                        failures.append(task["task_key"])
            _finish_task(child_db, run_id, task["task_key"], state,
                         child_run_id=result.get("run_id"), summary=_summary(result), error=message)
            if state == "SUCCEEDED":
                results[task["task_key"]] = result
            _emit({
                "type": "team_task_finished", "task_key": task["task_key"],
                "title": task["title"], "status": state, "error": message[:1000],
                "child_run_id": result.get("run_id"),
            })
        except Exception as error:  # 单个任务失败不阻断同层其他任务
            logger.warning("team task %s failed", task["task_key"], exc_info=True)
            failures.append(task["task_key"])
            _finish_task(child_db, run_id, task["task_key"], "FAILED", error=str(error)[:1000])
            _emit({
                "type": "team_task_finished", "task_key": task["task_key"],
                "title": task["title"], "status": "FAILED", "error": str(error)[:1000],
            })
        finally:
            child_db.close()

    cancellation_requested = False
    for level in task_levels(tasks):
        status_db = database.connect(tenant_id)
        try:
            root_status = status_db.execute(
                "SELECT status FROM execution_runs WHERE tenant_id=? AND id=?",
                (tenant_id, run_id),
            ).fetchone()
            cancellation_requested = bool(root_status and root_status["status"] == "cancelled")
        finally:
            status_db.close()
        if cancellation_requested:
            for pending in tasks:
                if pending["task_key"] not in results and pending["task_key"] not in failures:
                    _finish_task(db, run_id, pending["task_key"], "CANCELLED", error="由用户取消")
            break
        await asyncio.gather(*(
            run_task(task, {key: _summary(results[key]) for key in task["depends_on"] if key in results})
            for task in level
        ))
    status_db = database.connect(tenant_id)
    try:
        root_status = status_db.execute(
            "SELECT status FROM execution_runs WHERE tenant_id=? AND id=?",
            (tenant_id, run_id),
        ).fetchone()
        cancellation_requested = cancellation_requested or bool(root_status and root_status["status"] == "cancelled")
    finally:
        status_db.close()

    final_answer = "\n\n".join(
        f"## {task['title']}\n{_summary(results[task['task_key']])}"
        for task in tasks if task["task_key"] in results
    )
    status = "cancelled" if cancellation_requested else ("completed" if not failures else ("partial" if results else "failed"))
    error = "" if not failures else f"未完成的任务：{', '.join(failures)}"
    db.execute(
        "UPDATE agent_team_runs SET status=?,final_answer=?,error=?,completed_at=now() WHERE id=? AND tenant_id=?",
        (status, final_answer, error[:1000], run_id, tenant_id),
    )
    db.execute(
        "UPDATE agent_runs SET status=?,answer=?,updated_at=CURRENT_TIMESTAMP WHERE id=? AND tenant_id=?",
        (status, final_answer, supervisor_run_id, tenant_id),
    )
    execution_status = "cancelled" if status == "cancelled" else ("succeeded" if status == "completed" else "failed")
    db.execute(
        "UPDATE execution_runs SET status=?,completed_at=COALESCE(completed_at,now()),"
        "total_prompt_tokens=COALESCE((SELECT SUM(e.total_prompt_tokens) FROM agent_team_tasks x "
        "JOIN execution_runs e ON e.id=x.child_run_id WHERE x.team_run_id=?),0),"
        "total_completion_tokens=COALESCE((SELECT SUM(e.total_completion_tokens) FROM agent_team_tasks x "
        "JOIN execution_runs e ON e.id=x.child_run_id WHERE x.team_run_id=?),0),"
        "total_cost_usd=COALESCE((SELECT SUM(e.total_cost_usd) FROM agent_team_tasks x "
        "JOIN execution_runs e ON e.id=x.child_run_id WHERE x.team_run_id=?),0) "
        "WHERE tenant_id=? AND id=?",
        (execution_status, run_id, run_id, run_id, tenant_id, supervisor_run_id),
    )
    record_event(db, tenant_id=tenant_id, user_id=user_id, action="team.run.completed",
                 resource_type="agent_team_run", resource_id=run_id,
                 details={"team_id": team["id"], "tasks": len(tasks), "failed": len(failures)})
    db.commit()
    _emit({
        "type": "team_done",
        "status": status,
        "failed": len(failures),
        "summary": error or final_answer[:500],
    })
    return load_team_run(db, tenant_id, run_id)


def _start_task(db, run_id: str, task_key: str) -> None:
    db.execute(
        "UPDATE agent_team_tasks SET status='RUNNING',started_at=now() "
        "WHERE team_run_id=? AND task_key=?",
        (run_id, task_key),
    )
    db.commit()


def _finish_task(db, run_id: str, task_key: str, status: str, *, child_run_id: str | None = None,
                 summary: str = "", error: str = "") -> None:
    db.execute(
        "UPDATE agent_team_tasks SET status=?,child_run_id=?,result_summary=?,error=?,completed_at=now() "
        "WHERE team_run_id=? AND task_key=?",
        (status, child_run_id, summary, error[:1000], run_id, task_key),
    )
    db.commit()


def _depends_on(value: Any) -> list:
    """驱动可能把 jsonb 原样返回为字符串；按字符展开会把 "fix" 拆成单字符。"""
    if isinstance(value, str):
        try:
            value = json.loads(value)
        except ValueError:
            value = []
    return list(value or [])


def load_team_run(db, tenant_id: str, run_id: str) -> dict[str, Any]:
    run = db.execute(
        "SELECT id,team_id,knowledge_base_id,project_id,task_id,repository_id,workspace_id,"
        "objective,status,supervisor_run_id,final_answer,error,"
        "created_by,started_at,completed_at FROM agent_team_runs WHERE id=? AND tenant_id=?",
        (run_id, tenant_id),
    ).fetchone()
    if not run:
        raise KeyError(run_id)
    tasks = db.execute(
        "SELECT id,task_key,title,instruction,agent_id,depends_on,status,child_run_id,result_summary,"
        "error,started_at,completed_at FROM agent_team_tasks WHERE team_run_id=? ORDER BY task_key",
        (run_id,),
    ).fetchall()
    return {**dict(run), "tasks": [{**dict(task), "depends_on": _depends_on(task["depends_on"])} for task in tasks]}
