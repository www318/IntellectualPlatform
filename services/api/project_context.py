"""把项目上下文解析成一次运行实际使用的仓库与设备工作区。

E2E-04a 只负责「运行继承项目上下文」，不负责创建运行。这里集中做归属校验，
避免 Agent Run 与 Team Run 各写一份容易漂移的 SQL：

* 仓库必须属于同一 tenant / project；
* 显式传入的 workspace 必须属于同一 project 与仓库；
* 不跨设备推断工作区；只有显式的 workspace 或已认证 device 匹配时才返回。
"""
from __future__ import annotations

from fastapi import HTTPException
from services.agent_runtime.files_scope import FilesScopeError, normalize_scope


def resolve_task_project_id(db, tenant_id: str, task_id: str | None, project_id: str | None) -> str | None:
    """Validate a task and inherit its project when the caller omitted one."""
    if not task_id:
        return project_id
    task = db.execute(
        "SELECT id, project_id FROM tasks WHERE id=? AND tenant_id=?",
        (task_id, tenant_id),
    ).fetchone()
    if not task:
        raise HTTPException(404, "Task not found")
    task_project_id = str(task["project_id"]) if task["project_id"] else None
    if project_id and task_project_id != project_id:
        raise HTTPException(422, "Task belongs to a different project")
    return project_id or task_project_id


def resolve_project_run_context(
    db,
    tenant_id: str,
    project_id: str,
    repository_id: str | None = None,
    workspace_id: str | None = None,
    device_id: str | None = None,
) -> tuple[str | None, str | None]:
    project = db.execute(
        "SELECT id FROM projects WHERE id=? AND tenant_id=?",
        (project_id, tenant_id),
    ).fetchone()
    if not project:
        raise HTTPException(404, "Project not found")

    repository = db.execute(
        "SELECT id FROM project_repositories WHERE tenant_id=? AND project_id=?",
        (tenant_id, project_id),
    ).fetchone()
    resolved_repository = str(repository["id"]) if repository else None
    if device_id:
        device = db.execute(
            "SELECT id FROM devices WHERE tenant_id=? AND id=? AND status='active'",
            (tenant_id, device_id),
        ).fetchone()
        if not device:
            raise HTTPException(404, "Active registered device not found")
    if repository_id:
        if resolved_repository and str(repository_id) != resolved_repository:
            raise HTTPException(422, "Repository does not belong to this project")
        if not resolved_repository:
            raise HTTPException(409, "Project has no repository bound")
    if not resolved_repository:
        if workspace_id:
            raise HTTPException(409, "Project has no repository bound")
        return None, None

    if workspace_id:
        if not device_id:
            raise HTTPException(422, "An execution device is required for a workspace")
        workspace = db.execute(
            "SELECT id,device_id,status FROM project_workspaces WHERE tenant_id=? AND project_id=? "
            "AND repository_id=? AND id=?",
            (tenant_id, project_id, resolved_repository, workspace_id),
        ).fetchone()
        if not workspace:
            raise HTTPException(404, "Workspace not found for this project")
        if device_id and str(workspace["device_id"]) != str(device_id):
            raise HTTPException(422, "Workspace belongs to a different device")
        if str(workspace["status"]) not in {"active", "dirty"}:
            raise HTTPException(409, "Workspace is not available for execution")
        return resolved_repository, str(workspace["id"])

    if not device_id:
        return resolved_repository, None
    workspace = db.execute(
        "SELECT id FROM project_workspaces WHERE tenant_id=? AND project_id=? "
        "AND repository_id=? AND device_id=? AND status IN ('active','dirty') "
        "ORDER BY last_verified_at DESC NULLS LAST, created_at DESC LIMIT 1",
        (tenant_id, project_id, resolved_repository, device_id),
    ).fetchone()
    return resolved_repository, str(workspace["id"]) if workspace else None


def resolve_run_worktree(
    db,
    tenant_id: str,
    worktree_id: str | None,
    *,
    project_id: str | None = None,
    task_id: str | None = None,
    device_id: str | None = None,
    repository_id: str | None = None,
    workspace_id: str | None = None,
    requested_run_id: str | None = None,
) -> dict | None:
    """Load a device-local Worktree only after every owner link is verified."""
    if not worktree_id:
        return None
    row = db.execute(
        "SELECT w.*,d.status AS device_status,pw.status AS workspace_status,pw.git_root,t.files_scope,"
        "pr.repository_identity "
        "FROM agent_worktrees w "
        "JOIN devices d ON d.id=w.device_id AND d.tenant_id=w.tenant_id "
        "JOIN project_workspaces pw ON pw.id=w.workspace_id AND pw.tenant_id=w.tenant_id "
        "AND pw.device_id::text=w.device_id::text "
        "JOIN tasks t ON t.id=w.task_id AND t.tenant_id=w.tenant_id "
        "JOIN project_repositories pr ON pr.id=w.repository_id AND pr.tenant_id=w.tenant_id "
        "WHERE w.id=? AND w.tenant_id=?",
        (worktree_id, tenant_id),
    ).fetchone()
    if not row:
        raise HTTPException(404, "Worktree not found")
    if project_id and str(row["project_id"]) != str(project_id):
        raise HTTPException(422, "Worktree belongs to a different project")
    if task_id and str(row["task_id"]) != str(task_id):
        raise HTTPException(422, "Worktree belongs to a different task")
    if device_id and str(row["device_id"]) != str(device_id):
        raise HTTPException(422, "Worktree belongs to a different device")
    if repository_id and str(row["repository_id"]) != str(repository_id):
        raise HTTPException(422, "Worktree belongs to a different repository")
    if workspace_id and str(row["workspace_id"]) != str(workspace_id):
        raise HTTPException(422, "Worktree belongs to a different workspace")
    if str(row["device_status"]) != "active":
        raise HTTPException(409, "Worktree device is not active")
    if str(row["workspace_status"]) not in {"active", "dirty"}:
        raise HTTPException(409, "Worktree workspace is not available")
    allowed_statuses = {"ready"}
    if requested_run_id and str(row["assigned_run_id"] or "") == requested_run_id:
        allowed_statuses |= {"reserved", "running"}
    if str(row["status"]) not in allowed_statuses:
        raise HTTPException(409, "Worktree is already assigned or unavailable")
    if not row["files_scope"]:
        raise HTTPException(409, "Task must define a files_scope before execution")
    try:
        scope = normalize_scope(row["files_scope"])
    except FilesScopeError as error:
        raise HTTPException(409, "Task files_scope is invalid") from error
    return {
        "id": str(row["id"]),
        # 执行器按 worktree_id 读取授权上下文；只返回 id 会让 scoped run 在
        # 第一次文件工具调用时被判定为“没有授权 Worktree”。
        "worktree_id": str(row["id"]),
        "tenant_id": str(row["tenant_id"]),
        "project_id": str(row["project_id"]),
        "repository_id": str(row["repository_id"]),
        "repository_identity": str(row["repository_identity"]),
        "workspace_id": str(row["workspace_id"]),
        "task_id": str(row["task_id"]),
        "device_id": str(row["device_id"]),
        "path": str(row["path"]),
        "git_root": str(row["git_root"]),
        "branch": str(row["branch"]),
        "base_commit": str(row["base_commit"]),
        "files_scope": scope,
    }

# e2e-05d delivery baseline marker
