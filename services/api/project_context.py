"""把项目上下文解析成一次运行实际使用的仓库与设备工作区。

E2E-04a 只负责「运行继承项目上下文」，不负责创建运行。这里集中做归属校验，
避免 Agent Run 与 Team Run 各写一份容易漂移的 SQL：

* 仓库必须属于同一 tenant / project；
* 显式传入的 workspace 必须属于同一 project 与仓库；
* 未显式传入时，选择该项目最近一次校验通过的活动工作区。
"""
from __future__ import annotations

from fastapi import HTTPException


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
        workspace = db.execute(
            "SELECT id FROM project_workspaces WHERE tenant_id=? AND project_id=? "
            "AND repository_id=? AND id=?",
            (tenant_id, project_id, resolved_repository, workspace_id),
        ).fetchone()
        if not workspace:
            raise HTTPException(404, "Workspace not found for this project")
        return resolved_repository, str(workspace["id"])

    workspace = db.execute(
        "SELECT id FROM project_workspaces WHERE tenant_id=? AND project_id=? "
        "AND repository_id=? AND status IN ('active','dirty') "
        "ORDER BY last_verified_at DESC NULLS LAST, created_at DESC LIMIT 1",
        (tenant_id, project_id, resolved_repository),
    ).fetchone()
    return resolved_repository, str(workspace["id"]) if workspace else None
