"""多 Agent 团队：配置、发起一次团队运行、查看任务时间线。

HTTP 只做校验与视图组装；分解、受限子运行、预算与聚合都在
``services/agent_runtime/team.py``，路由不复制运行逻辑。
"""
from __future__ import annotations

import json
import uuid
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query

from services.agent_runtime import team as team_runtime
from services.api.database import get_db
from services.api.execution_events import append_run_event, ensure_execution_run
from services.api.project_context import (
    resolve_project_run_context, resolve_run_worktree, resolve_task_project_id,
)
from services.api.routers.common import audit, is_admin, owned_kb, require_admin
from services.api.routers.models import (
    TeamCreateRequest, TeamFixLoopRequest, TeamPlanRequest, TeamRunRequest,
)
from services.api.security import current_user

router = APIRouter()

TEAM_COLUMNS = (
    "t.id,t.name,t.description,t.supervisor_agent_id,t.max_parallel,t.max_tasks,t.created_at"
)


def _members(db, tenant_id: str, team_id: str) -> list[dict]:
    rows = db.execute(
        "SELECT m.agent_id AS id,m.agent_id,a.name,a.description FROM agent_team_members m "
        "JOIN agent_definitions a ON a.id=m.agent_id AND a.tenant_id=m.tenant_id "
        "WHERE m.team_id=? AND m.tenant_id=? AND m.enabled ORDER BY m.ordinal,m.created_at",
        (team_id, tenant_id),
    ).fetchall()
    return [dict(row) for row in rows]


def _view(db, tenant_id: str, row) -> dict:
    team = dict(row)
    team["members"] = [
        {"agent_id": member["agent_id"], "name": member["name"], "description": member["description"]}
        for member in _members(db, tenant_id, str(team["id"]))
    ]
    return team


def _load_team(db, tenant_id: str, team_id: str):
    row = db.execute(f"SELECT {TEAM_COLUMNS} FROM agent_teams t WHERE t.id=? AND t.tenant_id=?",
                     (team_id, tenant_id)).fetchone()
    if not row:
        raise HTTPException(404, "团队不存在")
    return row


@router.post("/api/teams/{team_id}/plan")
def plan_team(team_id: str, body: TeamPlanRequest,
              auth=Depends(current_user), db=Depends(get_db)):
    """Preview the existing Team planner output without creating a run."""
    team = _load_team(db, auth["tenant"], team_id)
    members = _members(db, auth["tenant"], team_id)
    if not members:
        raise HTTPException(409, "团队没有可用成员")
    limit = min(int(body.max_tasks or team["max_tasks"] or 6), team_runtime.MAX_TASKS_CEILING)
    return {"tasks": team_runtime.plan_tasks(body.objective, members, limit)}


@router.get("/api/teams")
def list_teams(auth=Depends(current_user), db=Depends(get_db)):
    rows = db.execute(
        f"SELECT {TEAM_COLUMNS},(SELECT COUNT(*) FROM agent_team_runs r WHERE r.team_id=t.id "
        "AND r.tenant_id=t.tenant_id) AS run_count FROM agent_teams t "
        "WHERE t.tenant_id=? ORDER BY t.created_at",
        (auth["tenant"],),
    ).fetchall()
    return [_view(db, auth["tenant"], row) for row in rows]


@router.post("/api/teams", status_code=201)
def create_team(body: TeamCreateRequest, auth=Depends(current_user), db=Depends(get_db)):
    require_admin(db, auth)
    member_ids = list(dict.fromkeys(body.member_ids))
    if body.supervisor_agent_id and body.supervisor_agent_id not in member_ids:
        member_ids.insert(0, body.supervisor_agent_id)
    if not member_ids:
        raise HTTPException(422, "团队至少需要一个成员 Agent")
    placeholders = ",".join("?" for _ in member_ids)
    owned = db.execute(
        f"SELECT id FROM agent_definitions WHERE tenant_id=? AND status='active' AND id IN ({placeholders})",
        (auth["tenant"], *member_ids),
    ).fetchall()
    if len(owned) != len(member_ids):
        raise HTTPException(422, "存在不属于当前租户或已停用的 Agent")
    supervisor = body.supervisor_agent_id or member_ids[0]
    team_id = str(uuid.uuid4())
    try:
        db.execute(
            "INSERT INTO agent_teams(id,tenant_id,name,description,supervisor_agent_id,max_parallel,max_tasks,created_by) "
            "VALUES(?,?,?,?,?,?,?,?)",
            (team_id, auth["tenant"], body.name, body.description, supervisor,
             body.max_parallel, body.max_tasks, auth["sub"]),
        )
        for ordinal, agent_id in enumerate(member_ids):
            db.execute(
                "INSERT INTO agent_team_members(id,tenant_id,team_id,agent_id,role,ordinal) "
                "VALUES(?,?,?,?,?,?)",
                (str(uuid.uuid4()), auth["tenant"], team_id, agent_id,
                 "supervisor" if agent_id == supervisor else "member", ordinal),
            )
        audit(db, auth, "team.create", "agent_team", team_id,
              {"members": len(member_ids), "max_tasks": body.max_tasks})
        db.commit()
    except HTTPException:
        raise
    except Exception as error:
        db.rollback()
        raise HTTPException(409, "团队名称已存在") from error
    return _view(db, auth["tenant"], _load_team(db, auth["tenant"], team_id))


@router.delete("/api/teams/{team_id}", status_code=204)
def delete_team(team_id: str, auth=Depends(current_user), db=Depends(get_db)):
    require_admin(db, auth)
    _load_team(db, auth["tenant"], team_id)
    db.execute("DELETE FROM agent_teams WHERE id=? AND tenant_id=?", (team_id, auth["tenant"]))
    audit(db, auth, "team.delete", "agent_team", team_id, {})
    db.commit()
    return None


@router.post("/api/teams/{team_id}/runs", status_code=201)
async def run_team(team_id: str, body: TeamRunRequest,
                   auth=Depends(current_user), db=Depends(get_db)):
    row = _load_team(db, auth["tenant"], team_id)
    if body.run_id:
        # Serialize same-key submissions around the Team row. execute_team_run
        # commits after persisting the run/task DAG, releasing this lock before
        # it starts waiting on Agent execution.
        db.execute(
            "SELECT id FROM agent_teams WHERE id=? AND tenant_id=? FOR UPDATE",
            (team_id, auth["tenant"]),
        ).fetchone()
        existing = db.execute(
            "SELECT id,team_id,created_by,objective FROM agent_team_runs WHERE id=? AND tenant_id=?",
            (body.run_id, auth["tenant"]),
        ).fetchone()
        if existing:
            if str(existing["created_by"] or "") != str(auth["sub"]):
                raise HTTPException(403, "Run is not visible to this user")
            if str(existing["team_id"]) != team_id or str(existing["objective"]) != body.objective:
                raise HTTPException(409, "Idempotency key was already used for another Team Run")
            return team_runtime.load_team_run(db, auth["tenant"], str(existing["id"]))
    owned_kb(db, auth["tenant"], body.knowledge_base_id)
    members = _members(db, auth["tenant"], team_id)
    if not members:
        raise HTTPException(409, "团队没有可用成员")
    project_id = resolve_task_project_id(db, auth["tenant"], body.task_id, body.project_id)
    repository_id = None
    workspace_id = None
    if not project_id and (body.repository_id or body.workspace_id):
        raise HTTPException(422, "Repository or workspace requires a project")
    if project_id:
        repository_id, workspace_id = resolve_project_run_context(
            db, auth["tenant"], project_id, body.repository_id, body.workspace_id, body.device_id,
        )
    worktrees = []
    if len(set(body.worktree_ids)) != len(body.worktree_ids):
        raise HTTPException(422, "Each Team child needs a distinct Worktree")
    for worktree_id in body.worktree_ids:
        worktree = resolve_run_worktree(
            db, auth["tenant"], worktree_id, project_id=project_id,
            task_id=body.task_id, device_id=body.device_id,
            repository_id=body.repository_id, workspace_id=body.workspace_id,
        )
        if not worktree:
            raise HTTPException(422, "Invalid Worktree binding")
        if worktrees and (worktree["task_id"] != worktrees[0]["task_id"]
                          or worktree["project_id"] != worktrees[0]["project_id"]):
            raise HTTPException(422, "Team Run Worktrees must share the same Project and Task")
        worktrees.append(worktree)
    if worktrees:
        if project_id and project_id != worktrees[0]["project_id"]:
            raise HTTPException(422, "Worktree belongs to a different project")
        project_id = worktrees[0]["project_id"]
        business_task_id = worktrees[0]["task_id"]
        repository_id = worktrees[0]["repository_id"]
        workspace_id = worktrees[0]["workspace_id"] if all(
            item["workspace_id"] == worktrees[0]["workspace_id"] for item in worktrees
        ) else None
    else:
        business_task_id = body.task_id
    team = dict(row)
    team_run_id = body.run_id or str(uuid.uuid4())

    def emit(event: dict) -> None:
        append_run_event(
            auth["tenant"], team_run_id, event,
            kind="team", created_by=auth["sub"],
        )

    try:
        result = await team_runtime.execute_team_run(
            db,
            tenant_id=auth["tenant"],
            user_id=auth["sub"],
            team=team,
            knowledge_base_id=body.knowledge_base_id,
            objective=body.objective,
            members=members,
            max_tasks=body.max_tasks,
            max_parallel=body.max_parallel,
            run_id=team_run_id,
            project_id=project_id,
            task_id=business_task_id,
            repository_id=repository_id,
            workspace_id=workspace_id,
            worktrees=worktrees,
            planned_tasks=body.planned_tasks,
            emit=emit,
        )
    except team_runtime.TeamPlanError as error:
        raise HTTPException(422, str(error)) from error
    ensure_execution_run(
        db, auth["tenant"], str(result["id"]), status="running", created_by=auth["sub"],
        project_id=project_id, task_id=business_task_id, kind="team",
        repository_id=repository_id, workspace_id=workspace_id,
    )
    audit(db, auth, "team.run", "agent_team_run", str(result["id"]),
          {"team_id": team_id, "tasks": len(result["tasks"]), "project_id": project_id})
    db.commit()
    return result


@router.post("/api/teams/{team_id}/fix-loops", status_code=201)
async def run_fix_loop(team_id: str, body: TeamFixLoopRequest,
                       auth=Depends(current_user), db=Depends(get_db)):
    """BRT-13：从 QA run 的 qa-verdict 发起确定性修复闭环（Coder 修复 → QA 回归）。

    编排逻辑全部复用 Team 层：任务图由 ``fix_loop`` 从 verdict 生成（不经
    LLM 分解），子 run 保留成员 Agent 自身的工具绑定与逐次审批链——Coder 的
    HIGH 写入工具只在用户逐次批准后才执行，闭环不放宽任何审批语义。
    """
    from services.agent_runtime import fix_loop
    from services.agent_runtime.presets import BROWSER_QA, WORKSPACE_CODER

    team = _load_team(db, auth["tenant"], team_id)
    members = _members(db, auth["tenant"], team_id)
    qa_member = next((m for m in members if m["name"] == BROWSER_QA.name), None)
    coder_member = next((m for m in members if m["name"] == WORKSPACE_CODER.name), None)
    if not qa_member or not coder_member:
        raise HTTPException(409, "修复闭环团队需要同时包含 Browser QA 与 Workspace Coder 成员")
    owned_kb(db, auth["tenant"], body.knowledge_base_id)

    qa_run = db.execute(
        "SELECT id,user_id,question,project_id,task_id FROM agent_runs WHERE id=? AND tenant_id=?",
        (body.qa_run_id, auth["tenant"]),
    ).fetchone()
    if not qa_run:
        raise HTTPException(404, "QA run 不存在")
    if str(qa_run["user_id"] or "") != str(auth["sub"]) and not is_admin(db, auth):
        raise HTTPException(403, "无权消费该 QA run 的验收结论")

    if body.run_id:
        existing = db.execute(
            "SELECT id,team_id,created_by FROM agent_team_runs WHERE id=? AND tenant_id=?",
            (body.run_id, auth["tenant"]),
        ).fetchone()
        if existing:
            if str(existing["created_by"] or "") != str(auth["sub"]):
                raise HTTPException(403, "Run is not visible to this user")
            if str(existing["team_id"]) != team_id:
                raise HTTPException(409, "Idempotency key was already used for another Team Run")
            return team_runtime.load_team_run(db, auth["tenant"], str(existing["id"]))

    verdict_row = db.execute(
        "SELECT id FROM artifacts WHERE tenant_id=? AND run_id=? AND artifact_key=? "
        "AND status='ready' ORDER BY version DESC LIMIT 1",
        (auth["tenant"], body.qa_run_id, fix_loop.VERDICT_ARTIFACT_KEY),
    ).fetchone()
    if not verdict_row:
        raise HTTPException(422, "该 QA run 尚未发布 qa-verdict 结论产物，无法发起修复闭环")
    from services.artifacts import tools as artifact_tools

    payload = artifact_tools.run_tool(
        "artifact_read", {"artifact_id": str(verdict_row["id"])},
        db=db, tenant_id=auth["tenant"], user_id=auth["sub"], can_read_all=is_admin(db, auth),
    )
    if payload.get("truncated"):
        raise HTTPException(422, "qa-verdict 超出读取上限，无法作为修复闭环输入")
    try:
        verdict = fix_loop.parse_verdict(str(payload.get("content") or ""))
        tasks = fix_loop.build_fix_tasks(
            verdict,
            qa_run_id=body.qa_run_id,
            coder_agent_id=str(coder_member["id"]),
            qa_agent_id=str(qa_member["id"]),
        )
    except fix_loop.FixLoopError as error:
        raise HTTPException(422, str(error)) from error

    objective = (
        f"[修复闭环] 源 QA run {body.qa_run_id}："
        f"{verdict['summary'] or 'Browser QA 验收存在 FAIL 项'}"
    )[:2000]
    project_id = str(qa_run["project_id"]) if qa_run["project_id"] else None
    business_task_id = str(qa_run["task_id"]) if qa_run["task_id"] else None
    team_run_id = body.run_id or str(uuid.uuid4())

    def emit(event: dict) -> None:
        append_run_event(auth["tenant"], team_run_id, event, kind="team", created_by=auth["sub"])

    try:
        result = await team_runtime.execute_team_run(
            db,
            tenant_id=auth["tenant"],
            user_id=auth["sub"],
            team=dict(team),
            knowledge_base_id=body.knowledge_base_id,
            objective=objective,
            members=members,
            run_id=team_run_id,
            project_id=project_id,
            task_id=business_task_id,
            planned_tasks=tasks,
            emit=emit,
        )
    except team_runtime.TeamPlanError as error:
        raise HTTPException(422, str(error)) from error
    ensure_execution_run(
        db, auth["tenant"], str(result["id"]), status="running", created_by=auth["sub"],
        project_id=project_id, task_id=business_task_id, kind="team",
    )
    # 回链：源 QA run 的时间线记录闭环发起，run 视图可直接反查修复结果。
    append_run_event(
        auth["tenant"], body.qa_run_id,
        {"type": "fix_loop_started", "team_run_id": str(result["id"]), "team_id": team_id,
         "failed_checks": [check["id"] for check in verdict["failed"]]},
        kind="team", created_by=auth["sub"],
    )
    audit(db, auth, "team.fix_loop", "agent_team_run", str(result["id"]),
          {"team_id": team_id, "qa_run_id": body.qa_run_id,
           "failed_checks": len(verdict["failed"])})
    db.commit()
    return result


@router.get("/api/team-runs")
def list_team_runs(limit: int = Query(default=20, ge=1, le=100),
                   supervisor_run_id: str | None = Query(default=None),
                   auth=Depends(current_user), db=Depends(get_db)):
    sql = (
        "SELECT r.id,r.team_id,t.name AS team_name,r.project_id,r.task_id,r.repository_id,r.workspace_id,"
        "r.objective,r.status,r.created_at,r.completed_at,"
        "(SELECT COUNT(*) FROM agent_team_tasks x WHERE x.team_run_id=r.id) AS task_count "
        "FROM agent_team_runs r JOIN agent_teams t ON t.id=r.team_id AND t.tenant_id=r.tenant_id "
        "WHERE r.tenant_id=?"
    )
    params: list[Any] = [auth["tenant"]]
    # 指挥中心按 supervisor run 精确反查 Team Run；只做只读过滤，不改变团队状态机。
    if supervisor_run_id:
        sql += " AND r.supervisor_run_id=?"
        params.append(supervisor_run_id)
    sql += " ORDER BY r.created_at DESC LIMIT ?"
    params.append(limit)
    rows = db.execute(sql, tuple(params)).fetchall()
    return [dict(row) for row in rows]


@router.get("/api/team-runs/{run_id}")
def get_team_run(run_id: str, auth=Depends(current_user), db=Depends(get_db)):
    try:
        return team_runtime.load_team_run(db, auth["tenant"], run_id)
    except KeyError as error:
        raise HTTPException(404, "团队运行不存在") from error


@router.post("/api/team-runs/{run_id}/cancel")
def cancel_team_run(run_id: str, auth=Depends(current_user), db=Depends(get_db)):
    run = db.execute(
        "SELECT team_id,supervisor_run_id,status,created_by FROM agent_team_runs "
        "WHERE id=? AND tenant_id=?",
        (run_id, auth["tenant"]),
    ).fetchone()
    if not run:
        raise HTTPException(404, "团队运行不存在")
    if str(run["created_by"] or "") != str(auth["sub"]) and not is_admin(db, auth):
        raise HTTPException(403, "无权取消该团队运行")
    if str(run["status"]).lower() in {"completed", "partial", "failed", "cancelled"}:
        raise HTTPException(409, "团队运行已经结束")
    supervisor_id = str(run["supervisor_run_id"])
    db.execute(
        "UPDATE execution_runs SET status='cancelled',completed_at=COALESCE(completed_at,now()) "
        "WHERE tenant_id=? AND id=? AND status NOT IN ('succeeded','failed','cancelled')",
        (auth["tenant"], run_id),
    )
    db.execute(
        "UPDATE agent_runs SET status='cancelled',answer='',updated_at=CURRENT_TIMESTAMP "
        "WHERE tenant_id=? AND (id=? OR parent_run_id=?) AND status NOT IN ('completed','failed','cancelled')",
        (auth["tenant"], supervisor_id, supervisor_id),
    )
    db.execute(
        "UPDATE execution_runs SET status='cancelled',completed_at=COALESCE(completed_at,now()) "
        "WHERE tenant_id=? AND id IN (SELECT id FROM agent_runs WHERE tenant_id=? "
        "AND (id=? OR parent_run_id=?)) AND status NOT IN ('succeeded','failed','cancelled')",
        (auth["tenant"], auth["tenant"], supervisor_id, supervisor_id),
    )
    db.execute(
        "UPDATE agent_run_questions SET status='cancelled',updated_at=CURRENT_TIMESTAMP "
        "WHERE tenant_id=? AND run_id IN (SELECT id FROM agent_runs WHERE tenant_id=? "
        "AND (id=? OR parent_run_id=?)) AND status='pending'",
        (auth["tenant"], auth["tenant"], supervisor_id, supervisor_id),
    )
    db.execute(
        "UPDATE tool_executions SET status='cancelled',completed_at=COALESCE(completed_at,now()) "
        "WHERE tenant_id=? AND run_id IN (SELECT id FROM agent_runs WHERE tenant_id=? "
        "AND (id=? OR parent_run_id=?)) AND status='waiting_approval'",
        (auth["tenant"], auth["tenant"], supervisor_id, supervisor_id),
    )
    db.execute(
        "UPDATE tool_approvals a SET status='expired',reason='Team Run cancelled',"
        "resolved_by=?,resolved_at=now() FROM tool_executions e "
        "WHERE a.execution_id=e.id AND a.tenant_id=e.tenant_id AND e.tenant_id=? "
        "AND e.run_id IN (SELECT id FROM agent_runs WHERE tenant_id=? "
        "AND (id=? OR parent_run_id=?)) AND a.status='pending'",
        (auth["sub"], auth["tenant"], auth["tenant"], supervisor_id, supervisor_id),
    )
    db.execute(
        "UPDATE agent_team_tasks SET status='CANCELLED',error='由用户取消',completed_at=now() "
        "WHERE tenant_id=? AND team_run_id=? AND status IN ('PENDING','RUNNING')",
        (auth["tenant"], run_id),
    )
    db.execute(
        "UPDATE agent_team_runs SET status='cancelled',error='由用户取消',completed_at=now() "
        "WHERE tenant_id=? AND id=?",
        (auth["tenant"], run_id),
    )
    audit(db, auth, "team.run.cancelled", "agent_team_run", run_id,
          {"team_id": str(run["team_id"])})
    db.commit()
    return {"run_id": run_id, "status": "cancelled"}


BOARD_COLUMNS = {
    "PENDING": "pending",
    "RUNNING": "running",
    "SUCCEEDED": "succeeded",
    "FAILED": "failed",
    "BUDGET_EXCEEDED": "failed",
    "CANCELLED": "failed",
}


@router.get("/api/team-runs/{run_id}/board")
def get_team_board(run_id: str, auth=Depends(current_user), db=Depends(get_db)):
    """看板四列 + 完整任务明细；Replay 复用 /api/runs/{id}/events。"""
    run = db.execute(
        "SELECT r.id,r.team_id,r.project_id,r.task_id,r.repository_id,r.workspace_id,r.supervisor_run_id,"
        "r.objective,r.status,r.error,r.created_by,r.created_at,r.completed_at,"
        "COALESCE((SELECT SUM(e.total_prompt_tokens+e.total_completion_tokens) "
        "FROM agent_team_tasks x JOIN execution_runs e ON e.id=x.child_run_id "
        "WHERE x.team_run_id=r.id),0) AS total_tokens,"
        "COALESCE((SELECT SUM(e.total_cost_usd) FROM agent_team_tasks x "
        "JOIN execution_runs e ON e.id=x.child_run_id WHERE x.team_run_id=r.id),0) AS total_cost_usd,"
        "t.name AS team_name "
        "FROM agent_team_runs r "
        "LEFT JOIN agent_teams t ON t.id=r.team_id AND t.tenant_id=r.tenant_id "
        "WHERE r.id=? AND r.tenant_id=?",
        (run_id, auth["tenant"]),
    ).fetchone()
    if not run:
        raise HTTPException(404, "团队运行不存在")
    if str(run["created_by"] or "") != str(auth["sub"]) and not is_admin(db, auth):
        raise HTTPException(403, "无权查看该团队运行")

    rows = db.execute(
        "SELECT x.id,x.task_key,x.title,x.instruction,x.agent_id,x.status,x.depends_on,"
        "x.child_run_id,x.worktree_id,x.result_summary,x.error,x.started_at,x.completed_at,"
        "w.branch AS worktree_branch,w.status AS worktree_status,w.device_id AS worktree_device_id,"
        "a.name AS agent_name "
        "FROM agent_team_tasks x "
        "LEFT JOIN agent_definitions a ON a.id=x.agent_id AND a.tenant_id=x.tenant_id "
        "LEFT JOIN agent_worktrees w ON w.id=x.worktree_id AND w.tenant_id=x.tenant_id "
        "WHERE x.team_run_id=? AND x.tenant_id=? ORDER BY x.task_key",
        (run_id, auth["tenant"]),
    ).fetchall()

    columns = {"pending": [], "running": [], "succeeded": [], "failed": []}
    stats = {"total": 0, "pending": 0, "running": 0, "succeeded": 0, "failed": 0}
    tasks = []
    task_scope = None
    if run["task_id"]:
        scope_row = db.execute(
            "SELECT files_scope FROM tasks WHERE id=? AND tenant_id=?",
            (run["task_id"], auth["tenant"]),
        ).fetchone()
        if scope_row:
            task_scope = scope_row["files_scope"]
    for row in rows:
        raw_status = str(row["status"] or "").upper()
        column = BOARD_COLUMNS.get(raw_status, "pending")
        depends_on = row["depends_on"]
        if isinstance(depends_on, str):
            try:
                depends_on = json.loads(depends_on)
            except ValueError:
                depends_on = []
        task = {
            "id": str(row["id"]),
            "task_key": row["task_key"],
            "title": row["title"],
            "instruction": row["instruction"],
            "agent_id": str(row["agent_id"]) if row["agent_id"] else None,
            "agent_name": row["agent_name"],
            "status": row["status"],
            "column": column,
            "depends_on": list(depends_on or []),
            "child_run_id": str(row["child_run_id"]) if row["child_run_id"] else None,
            "result_summary": row["result_summary"],
            "error": row["error"],
            "started_at": row["started_at"],
            "completed_at": row["completed_at"],
            "worktree": ({
                "id": str(row["worktree_id"]), "branch": row["worktree_branch"],
                "status": row["worktree_status"], "device_id": row["worktree_device_id"],
            } if row["worktree_id"] else None),
        }
        tasks.append(task)
        columns[column].append(task["task_key"])
        stats[column] += 1
        stats["total"] += 1

    return {
        "run": {
            "id": str(run["id"]),
            "team_id": str(run["team_id"]),
            "team_name": run["team_name"],
            "supervisor_run_id": str(run["supervisor_run_id"]) if run["supervisor_run_id"] else None,
            "objective": run["objective"],
            "status": run["status"],
            "error": run["error"],
            "created_at": run["created_at"],
            "completed_at": run["completed_at"],
            "files_scope": task_scope,
            "total_tokens": int(run["total_tokens"] or 0),
            "total_cost_usd": float(run["total_cost_usd"] or 0),
        },
        "columns": columns,
        "stats": stats,
        "tasks": tasks,
    }
