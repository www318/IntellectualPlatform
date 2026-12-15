"""多 Agent 团队：配置、发起一次团队运行、查看任务时间线。

HTTP 只做校验与视图组装；分解、受限子运行、预算与聚合都在
``services/agent_runtime/team.py``，路由不复制运行逻辑。
"""
from __future__ import annotations

import json
import hashlib
import uuid
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, ConfigDict
from starlette.concurrency import run_in_threadpool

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


# ---- response models -------------------------------------------------------


class TeamMemberModel(BaseModel):
    model_config = ConfigDict(extra="allow")

    agent_id: str
    name: str
    description: str


class TeamViewModel(BaseModel):
    """Team view; ``run_count`` is only present on the list endpoint."""

    model_config = ConfigDict(extra="allow")

    id: str
    name: str
    description: str
    supervisor_agent_id: str | None = None
    max_parallel: int
    max_tasks: int
    created_at: Any = None
    run_count: int | None = None
    members: list[TeamMemberModel]


class TeamPlanTaskModel(BaseModel):
    model_config = ConfigDict(extra="allow")

    task_key: str
    title: str
    instruction: str
    agent_id: str
    depends_on: list[str]


class TeamPlanResponseModel(BaseModel):
    model_config = ConfigDict(extra="allow")

    tasks: list[TeamPlanTaskModel]


class TeamRunTaskModel(BaseModel):
    model_config = ConfigDict(extra="allow")

    id: str
    task_key: str
    title: str
    instruction: str
    agent_id: str | None = None
    depends_on: list[str]
    status: str
    child_run_id: str | None = None
    result_summary: str
    error: str
    started_at: Any = None
    completed_at: Any = None


class TeamRunModel(BaseModel):
    model_config = ConfigDict(extra="allow")

    id: str
    team_id: str
    knowledge_base_id: str
    project_id: str | None = None
    task_id: str | None = None
    repository_id: str | None = None
    workspace_id: str | None = None
    objective: str
    status: str
    supervisor_run_id: str | None = None
    final_answer: str
    error: str
    created_by: str | None = None
    started_at: Any = None
    completed_at: Any = None
    tasks: list[TeamRunTaskModel]


class TeamRunSummaryModel(BaseModel):
    model_config = ConfigDict(extra="allow")

    id: str
    team_id: str
    team_name: str
    project_id: str | None = None
    task_id: str | None = None
    repository_id: str | None = None
    workspace_id: str | None = None
    objective: str
    status: str
    created_at: Any = None
    completed_at: Any = None
    task_count: int


class TeamCancelModel(BaseModel):
    model_config = ConfigDict(extra="allow")

    run_id: str
    status: str


class TeamBoardRunModel(BaseModel):
    model_config = ConfigDict(extra="allow")

    id: str
    team_id: str
    project_id: str | None = None
    team_name: str | None = None
    supervisor_run_id: str | None = None
    objective: str
    status: str
    error: str
    created_at: Any = None
    completed_at: Any = None
    files_scope: Any = None
    total_tokens: int
    total_cost_usd: float


class TeamBoardColumnsModel(BaseModel):
    model_config = ConfigDict(extra="allow")

    pending: list[str]
    running: list[str]
    succeeded: list[str]
    failed: list[str]


class TeamBoardStatsModel(BaseModel):
    model_config = ConfigDict(extra="allow")

    total: int
    pending: int
    running: int
    succeeded: int
    failed: int


class TeamBoardWorktreeModel(BaseModel):
    model_config = ConfigDict(extra="allow")

    id: str
    branch: str | None = None
    status: str | None = None
    device_id: str | None = None


class TeamBoardTaskModel(BaseModel):
    model_config = ConfigDict(extra="allow")

    id: str
    task_key: str
    title: str
    instruction: str
    agent_id: str | None = None
    agent_name: str | None = None
    status: str
    column: str
    depends_on: list[str]
    child_run_id: str | None = None
    result_summary: str
    error: str
    started_at: Any = None
    completed_at: Any = None
    worktree: TeamBoardWorktreeModel | None = None


class TeamBoardModel(BaseModel):
    model_config = ConfigDict(extra="allow")

    run: TeamBoardRunModel
    columns: TeamBoardColumnsModel
    stats: TeamBoardStatsModel
    tasks: list[TeamBoardTaskModel]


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


@router.post("/api/teams/{team_id}/plan", response_model=TeamPlanResponseModel, response_model_exclude_unset=True)
def plan_team(team_id: str, body: TeamPlanRequest,
              auth=Depends(current_user), db=Depends(get_db)):
    """Preview the existing Team planner output without creating a run."""
    team = _load_team(db, auth["tenant"], team_id)
    members = _members(db, auth["tenant"], team_id)
    if not members:
        raise HTTPException(409, "团队没有可用成员")
    limit = min(int(body.max_tasks or team["max_tasks"] or 6), team_runtime.MAX_TASKS_CEILING)
    return {"tasks": team_runtime.plan_tasks(body.objective, members, limit)}


@router.get("/api/teams", response_model=list[TeamViewModel], response_model_exclude_unset=True)
def list_teams(auth=Depends(current_user), db=Depends(get_db)):
    rows = db.execute(
        f"SELECT {TEAM_COLUMNS},(SELECT COUNT(*) FROM agent_team_runs r WHERE r.team_id=t.id "
        "AND r.tenant_id=t.tenant_id) AS run_count FROM agent_teams t "
        "WHERE t.tenant_id=? ORDER BY t.created_at",
        (auth["tenant"],),
    ).fetchall()
    return [_view(db, auth["tenant"], row) for row in rows]


@router.post("/api/teams", status_code=201, response_model=TeamViewModel, response_model_exclude_unset=True)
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


@router.post("/api/teams/{team_id}/runs", status_code=201, response_model=TeamRunModel, response_model_exclude_unset=True)
async def run_team(team_id: str, body: TeamRunRequest,
                   auth=Depends(current_user), db=Depends(get_db)):
    def prepare() -> dict[str, Any]:
        """校验并解析运行上下文；整段同步 DB 只做一次线程切换。"""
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
                return {"replay": team_runtime.load_team_run(db, auth["tenant"], str(existing["id"]))}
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
        return {
            "team": dict(row), "members": members, "project_id": project_id,
            "business_task_id": business_task_id, "repository_id": repository_id,
            "workspace_id": workspace_id, "worktrees": worktrees,
        }

    prepared = await run_in_threadpool(prepare)
    if "replay" in prepared:
        return prepared["replay"]
    team = prepared["team"]
    members = prepared["members"]
    project_id = prepared["project_id"]
    business_task_id = prepared["business_task_id"]
    repository_id = prepared["repository_id"]
    workspace_id = prepared["workspace_id"]
    worktrees = prepared["worktrees"]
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

    def finalize() -> None:
        ensure_execution_run(
            db, auth["tenant"], str(result["id"]), status="running", created_by=auth["sub"],
            project_id=project_id, task_id=business_task_id, kind="team",
            repository_id=repository_id, workspace_id=workspace_id,
        )
        audit(db, auth, "team.run", "agent_team_run", str(result["id"]),
              {"team_id": team_id, "tasks": len(result["tasks"]), "project_id": project_id})
        db.commit()

    await run_in_threadpool(finalize)
    return result


@router.post("/api/teams/{team_id}/fix-loops", status_code=201, response_model=TeamRunModel, response_model_exclude_unset=True)
async def run_fix_loop(team_id: str, body: TeamFixLoopRequest,
                       auth=Depends(current_user), db=Depends(get_db)):
    """BRT-13：从 QA run 的 qa-verdict 发起确定性修复闭环（Coder 修复 → QA 回归）。

    编排逻辑全部复用 Team 层：任务图由 ``fix_loop`` 从 verdict 生成（不经
    LLM 分解），子 run 保留成员 Agent 自身的工具绑定与逐次审批链——Coder 的
    HIGH 写入工具只在用户逐次批准后才执行，闭环不放宽任何审批语义。
    """
    from services.agent_runtime import fix_loop
    from services.agent_runtime.presets import BROWSER_QA, WORKSPACE_CODER
    from services.artifacts import tools as artifact_tools

    def prepare() -> dict[str, Any]:
        """校验源 QA 上下文并解析闭环参数；整段同步 DB/S3 只做一次线程切换。"""
        team = _load_team(db, auth["tenant"], team_id)
        members = _members(db, auth["tenant"], team_id)
        qa_member = next((m for m in members if m["name"] == BROWSER_QA.name), None)
        coder_member = next((m for m in members if m["name"] == WORKSPACE_CODER.name), None)
        if not qa_member or not coder_member:
            raise HTTPException(409, "修复闭环团队需要同时包含 Browser QA 与 Workspace Coder 成员")
        owned_kb(db, auth["tenant"], body.knowledge_base_id)

        qa_run = db.execute(
            "SELECT id,user_id,agent_id,status,question,project_id,task_id,device_id,worktree_id "
            "FROM agent_runs WHERE id=? AND tenant_id=?",
            (body.qa_run_id, auth["tenant"]),
        ).fetchone()
        if not qa_run:
            raise HTTPException(404, "QA run 不存在")
        if str(qa_run["user_id"] or "") != str(auth["sub"]) and not is_admin(db, auth):
            raise HTTPException(403, "无权消费该 QA run 的验收结论")
        if str(qa_run["agent_id"] or "") != str(qa_member["id"]):
            raise HTTPException(422, "源 Run 不是该团队 Browser QA Agent 的运行")
        if str(qa_run["status"] or "").lower() not in {"succeeded", "completed"}:
            raise HTTPException(422, "源 QA Run 尚未成功终结")

        # Require the source QA to have a server-validated project execution context.
        # The source Worktree is evidence context only; Coder and Regression must
        # receive two distinct, explicitly bound Worktrees supplied by the caller.
        source_execution = db.execute(
            "SELECT repository_id,workspace_id,worktree_id FROM execution_runs "
            "WHERE tenant_id=? AND kind='agent' AND subject_id=?",
            (auth["tenant"], body.qa_run_id),
        ).fetchone()
        project_id = str(qa_run["project_id"]) if qa_run["project_id"] else None
        business_task_id = str(qa_run["task_id"]) if qa_run["task_id"] else None
        source_device_id = str(qa_run["device_id"]) if qa_run["device_id"] else None
        source_worktree_id = str(qa_run["worktree_id"] or (source_execution["worktree_id"] if source_execution else "") or "")
        if not project_id or not business_task_id or not source_device_id or not source_worktree_id or not source_execution:
            raise HTTPException(422, "源 QA Run 缺少可信 Project/Task/Device/Worktree 执行上下文")
        source_worktree = db.execute(
            "SELECT w.id,w.project_id,w.repository_id,w.workspace_id,w.task_id,w.device_id,w.base_commit,"
            "w.status,w.assigned_run_id,d.status AS device_status,pw.status AS workspace_status "
            "FROM agent_worktrees w JOIN devices d ON d.id=w.device_id AND d.tenant_id=w.tenant_id "
            "JOIN project_workspaces pw ON pw.id=w.workspace_id AND pw.tenant_id=w.tenant_id "
            "WHERE w.tenant_id=? AND w.id=? AND w.project_id=? AND w.task_id=? AND w.device_id=? "
            "AND w.repository_id=? AND w.workspace_id=?",
            (auth["tenant"], source_worktree_id, project_id, business_task_id, source_device_id,
             source_execution["repository_id"], source_execution["workspace_id"]),
        ).fetchone()
        if (source_worktree and (str(source_worktree["assigned_run_id"] or "") != body.qa_run_id
                or str(source_worktree["device_status"]) != "active"
                or str(source_worktree["workspace_status"]) not in {"active", "dirty"})):
            source_worktree = None
        if not source_worktree:
            raise HTTPException(422, "源 QA Worktree 不再是有效的可信上下文")
        verdict_row = db.execute(
            "SELECT id,agent_id,workspace_id,version,sha256 FROM artifacts "
            "WHERE tenant_id=? AND run_id=? AND artifact_key=? "
            "AND status='ready' ORDER BY version DESC LIMIT 1",
            (auth["tenant"], body.qa_run_id, fix_loop.VERDICT_ARTIFACT_KEY),
        ).fetchone()
        if not verdict_row:
            raise HTTPException(422, "该 QA run 尚未发布 qa-verdict 结论产物，无法发起修复闭环")
        if str(verdict_row["agent_id"] or "") != str(qa_member["id"]):
            raise HTTPException(422, "qa-verdict 不是该 Browser QA Agent 发布的产物")
        if not verdict_row["sha256"]:
            raise HTTPException(422, "qa-verdict 缺少服务端内容摘要")
        payload = artifact_tools.run_tool(
            "artifact_read", {"artifact_id": str(verdict_row["id"])},
            db=db, tenant_id=auth["tenant"], user_id=auth["sub"], can_read_all=is_admin(db, auth),
        )
        if payload.get("truncated"):
            raise HTTPException(422, "qa-verdict 超出读取上限，无法作为修复闭环输入")
        actual_verdict_hash = hashlib.sha256(str(payload.get("content") or "").encode("utf-8")).hexdigest()
        if actual_verdict_hash != str(verdict_row["sha256"]):
            raise HTTPException(422, "qa-verdict 内容摘要与 Artifact 记录不一致")
        try:
            verdict = fix_loop.parse_verdict(str(payload.get("content") or ""))
            if len(verdict["checks"]) > fix_loop.MAX_FAILED_ITEMS:
                raise fix_loop.FixLoopError("单次回归最多支持 12 个验收点，请拆分任务")
            for check in verdict["failed"]:
                evidence_ids = fix_loop._artifact_ids(check)
                if not evidence_ids:
                    raise fix_loop.FixLoopError(f"FAIL 项 {check['id']} 缺少证据 Artifact")
                for evidence_id in evidence_ids:
                    try:
                        evidence_id = str(uuid.UUID(evidence_id))
                    except ValueError as error:
                        raise fix_loop.FixLoopError("证据 Artifact ID 无效") from error
                    evidence = db.execute(
                        "SELECT id,run_id,status,sha256 FROM artifacts WHERE id=? AND tenant_id=? AND artifact_key LIKE 'browser-evidence/%'",
                        (evidence_id, auth["tenant"]),
                    ).fetchone()
                    if (not evidence or str(evidence["run_id"] or "") != body.qa_run_id
                            or evidence["status"] != "ready" or not evidence["sha256"]):
                        raise fix_loop.FixLoopError(
                            f"FAIL 项 {check['id']} 引用了无效或不属于源 QA Run 的证据 Artifact"
                        )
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
        team_run_id = body.run_id or str(uuid.uuid4())

        if body.run_id:
            existing = db.execute(
                "SELECT 1 FROM agent_team_runs r WHERE r.id=? AND r.tenant_id=? AND NOT EXISTS "
                "(SELECT 1 FROM browser_fix_loop_claims c WHERE c.team_run_id=r.id "
                "AND c.tenant_id=r.tenant_id AND c.verdict_artifact_id=?)",
                (team_run_id, auth["tenant"], verdict_row["id"]),
            ).fetchone()
            if existing:
                raise HTTPException(409, "运行 ID 已用于其他任务")

        # The V151 unique identity serializes concurrent submissions across API
        # workers. execute_team_run inserts the Team Run and commits the pending
        # deferrable FK in the same first transaction. If another request won,
        # return that durable run regardless of this request's run_id.
        claim = db.execute(
            "INSERT INTO browser_fix_loop_claims(tenant_id,source_qa_run_id,verdict_artifact_id,"
            "verdict_version,verdict_sha256,generation,team_run_id,created_by) VALUES(?,?,?,?,?,1,?,?) "
            "ON CONFLICT (tenant_id,source_qa_run_id,verdict_artifact_id,verdict_version,generation) DO NOTHING "
            "RETURNING team_run_id",
            (auth["tenant"], body.qa_run_id, verdict_row["id"], verdict_row["version"],
             actual_verdict_hash, team_run_id, auth["sub"]),
        ).fetchone()
        if not claim:
            existing_claim = db.execute(
                "SELECT c.team_run_id,r.team_id,r.created_by FROM browser_fix_loop_claims c "
                "JOIN agent_team_runs r ON r.id=c.team_run_id AND r.tenant_id=c.tenant_id "
                "WHERE c.tenant_id=? AND c.source_qa_run_id=? AND c.verdict_artifact_id=? "
                "AND c.verdict_version=? AND c.generation=1",
                (auth["tenant"], body.qa_run_id, verdict_row["id"], verdict_row["version"]),
            ).fetchone()
            if not existing_claim:
                raise HTTPException(409, "Fix Loop claim exists but its Team Run is not yet recoverable")
            if str(existing_claim["created_by"] or "") != str(auth["sub"]) and not is_admin(db, auth):
                raise HTTPException(403, "Fix Loop is not visible to this user")
            if str(existing_claim["team_id"]) != team_id:
                raise HTTPException(409, "该 QA Verdict 已被另一个团队用于 Fix Loop")
            return {"replay": team_runtime.load_team_run(db, auth["tenant"], str(existing_claim["team_run_id"]))}

        worktrees = []
        if len(set(body.worktree_ids)) != 2 or source_worktree_id in body.worktree_ids:
            raise HTTPException(422, "Coder 与 Regression 必须使用两个不同于源 QA 的 Worktree")
        for worktree_id in body.worktree_ids:
            worktree = resolve_run_worktree(
                db, auth["tenant"], worktree_id, project_id=project_id,
                task_id=business_task_id, device_id=source_device_id,
                repository_id=source_worktree["repository_id"],
                workspace_id=source_worktree["workspace_id"],
            )
            if not worktree:
                raise HTTPException(422, "Fix Loop Worktree 必须处于 ready 且属于源 Run 的项目上下文")
            worktrees.append(worktree)
        return {
            "team": team, "members": members, "qa_member": qa_member, "verdict": verdict,
            "source_verdict_artifact_id": str(verdict_row["id"]),
            "tasks": tasks, "objective": objective, "team_run_id": team_run_id,
            "project_id": project_id, "business_task_id": business_task_id,
            "source_worktree": source_worktree, "worktrees": worktrees,
        }

    prepared = await run_in_threadpool(prepare)
    if "replay" in prepared:
        return prepared["replay"]
    team = prepared["team"]
    members = prepared["members"]
    qa_member = prepared["qa_member"]
    verdict = prepared["verdict"]
    tasks = prepared["tasks"]
    objective = prepared["objective"]
    team_run_id = prepared["team_run_id"]
    project_id = prepared["project_id"]
    business_task_id = prepared["business_task_id"]
    source_worktree = prepared["source_worktree"]
    worktrees = prepared["worktrees"]
    source_verdict_artifact_id = prepared["source_verdict_artifact_id"]
    # Filled by validate_child only after the complete regression report has
    # passed the server-side fresh-evidence checks.
    verified: dict[str, Any] = {}

    def validate_child(child_db, task, result):
        child_id = result.get("run_id")
        if not child_id:
            raise fix_loop.FixLoopError("子任务没有运行记录")
        if task["task_key"] == "fix":
            write = child_db.execute(
                "SELECT 1 FROM agent_run_steps WHERE tenant_id=? AND run_id=? "
                "AND tool_name IN ('local_write_file','local_apply_patch') "
                "AND status='completed' LIMIT 1", (auth["tenant"], child_id),
            ).fetchone()
            if not write:
                raise fix_loop.FixLoopError("编码任务缺少已完成的文件修改记录")
            return
        row = child_db.execute(
            "SELECT id,sha256 FROM artifacts WHERE tenant_id=? AND run_id=? AND agent_id=? "
            "AND artifact_key=? AND status='ready' ORDER BY version DESC LIMIT 1",
            (auth["tenant"], child_id, qa_member["id"], fix_loop.VERDICT_ARTIFACT_KEY),
        ).fetchone()
        if not row:
            raise fix_loop.FixLoopError("回归任务未发布 qa-verdict")
        artifact = artifact_tools.run_tool(
            "artifact_read", {"artifact_id": str(row["id"])}, db=child_db,
            tenant_id=auth["tenant"], user_id=auth["sub"],
        )
        content = str(artifact.get("content") or "")
        if artifact.get("truncated") or hashlib.sha256(content.encode()).hexdigest() != row["sha256"]:
            raise fix_loop.FixLoopError("回归报告摘要不匹配或内容被截断")
        fresh_evidence = fix_loop.validate_regression(verdict, content)
        for key in fresh_evidence:
            evidence = child_db.execute(
                "SELECT 1 FROM artifacts WHERE tenant_id=? AND run_id=? AND id=? "
                "AND status='ready' AND sha256<>'' AND artifact_key LIKE 'browser-evidence/%'",
                (auth["tenant"], child_id, str(uuid.UUID(key))),
            ).fetchone()
            if not evidence:
                raise fix_loop.FixLoopError("回归证据不属于本次浏览器运行")
        verified.update({
            "artifact_id": str(row["id"]),
            "verdict": fix_loop.parse_verdict(content, require_failure=False),
            "evidence_ids": fresh_evidence,
        })
        result["answer"] = f"回归通过，验收报告 /api/artifacts/{row['id']}\n" + str(result.get("answer") or "")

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
            repository_id=source_worktree["repository_id"],
            workspace_id=source_worktree["workspace_id"],
            worktrees=worktrees,
            planned_tasks=tasks,
            validate_result=validate_child,
            emit=emit,
        )
    except team_runtime.TeamPlanError as error:
        raise HTTPException(422, str(error)) from error

    def finalize() -> None:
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

        # BRT-13 / delivery：闭环通过后，把服务端证据自动汇总成一条可回溯的
        # 交付尝试，写在 Team Run 自己身上（而不是源 QA run）。手动 delivery
        # 入口继续可用；这里复用同一套校验、digest 与审计逻辑。
        if str(result.get("status") or "").lower() == "completed" and verified:
            from services.api.routers import runs as runs_router

            def load_steps(run_id: str) -> list[dict[str, Any]]:
                rows = db.execute(
                    "SELECT step_index,tool_name,status,arguments_json,result_json "
                    "FROM agent_run_steps WHERE tenant_id=? AND run_id=? ORDER BY step_index",
                    (auth["tenant"], run_id),
                ).fetchall()
                return [
                    {
                        "step_index": row["step_index"],
                        "tool_name": row["tool_name"],
                        "status": row["status"],
                        "arguments_json": row["arguments_json"],
                        "result_json": row["result_json"],
                    }
                    for row in rows
                ]

            by_key = {str(task.get("task_key") or ""): task for task in result.get("tasks", [])}
            fix_task = by_key.get("fix") or {}
            regression_task = by_key.get("regression") or {}
            fix_run_id = str(fix_task.get("child_run_id") or "")
            regression_run_id = str(regression_task.get("child_run_id") or "")
            if fix_run_id and regression_run_id:
                existing_no = db.execute(
                    "SELECT COALESCE(MAX(attempt_no),0) AS attempt_no FROM run_delivery_attempts "
                    "WHERE tenant_id=? AND run_id=?",
                    (auth["tenant"], str(result["id"])),
                ).fetchone()
                attempt_no = int(existing_no["attempt_no"] or 0) + 1
                payload = fix_loop.build_delivery_attempt(
                    team_run_id=str(result["id"]),
                    qa_run_id=body.qa_run_id,
                    source_verdict=verdict,
                    source_verdict_artifact_id=source_verdict_artifact_id,
                    regression_verdict=verified["verdict"],
                    regression_verdict_artifact_id=verified["artifact_id"],
                    fix_run_id=fix_run_id,
                    regression_run_id=regression_run_id,
                    fix_steps=load_steps(fix_run_id),
                    regression_steps=load_steps(regression_run_id),
                    regression_evidence_ids=verified["evidence_ids"],
                    worktrees=worktrees,
                    tasks=result.get("tasks", []),
                    attempt_no=attempt_no,
                )
                payload["operation_id"] = f"team-fix-loop:{result['id']}"
                recorded = runs_router.record_run_delivery(
                    str(result["id"]), runs_router.DeliveryAttemptCreate.model_validate(payload),
                    auth=auth, db=db,
                )
                result["delivery_attempt"] = {
                    "id": recorded["id"], "attempt_no": recorded["attempt_no"],
                    "status": recorded["status"], "digest": recorded["digest"],
                    "operation_id": recorded.get("operation_id"),
                }
        db.commit()

    await run_in_threadpool(finalize)
    return result


@router.get("/api/team-runs", response_model=list[TeamRunSummaryModel], response_model_exclude_unset=True)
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


@router.get("/api/team-runs/{run_id}", response_model=TeamRunModel, response_model_exclude_unset=True)
def get_team_run(run_id: str, auth=Depends(current_user), db=Depends(get_db)):
    try:
        return team_runtime.load_team_run(db, auth["tenant"], run_id)
    except KeyError as error:
        raise HTTPException(404, "团队运行不存在") from error


@router.post("/api/team-runs/{run_id}/cancel", response_model=TeamCancelModel, response_model_exclude_unset=True)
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


@router.get("/api/team-runs/{run_id}/board", response_model=TeamBoardModel, response_model_exclude_unset=True)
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
            "project_id": str(run["project_id"]) if run["project_id"] else None,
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
