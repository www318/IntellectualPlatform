"""Project membership, tasks, dependencies and Agent assignments.

A task is a business goal that may be executed many times; it is never equated
with a single run. Membership and task owner/assignee always reference the
Python auth ``users`` table (the single identity authority).
"""
from __future__ import annotations

import json
import uuid
from datetime import UTC, datetime
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, ConfigDict

from services.api.database import get_db, is_integrity_error
from services.api.routers.common import audit, require_admin
from services.api.routers.models import (
    ProjectMemberRequest,
    TaskAssignmentRequest,
    TaskCreateRequest,
    TaskDependencyRequest,
    TaskUpdateRequest,
)
from services.api.security import current_user
from services.agent_runtime.files_scope import FilesScopeError, normalize_scope

router = APIRouter()


# --- response models -------------------------------------------------------
# See costs.py for the pattern: extra="allow" plus response_model_exclude_unset
# keeps the wire format compatible while publishing the shape.


class ProjectMember(BaseModel):
    model_config = ConfigDict(extra="allow")

    id: str
    user_id: str
    role: str
    email: str | None = None
    display_name: str | None = None
    created_at: str | None = None


class ProjectMemberCreated(BaseModel):
    project_id: str
    user_id: str
    role: str


class Task(BaseModel):
    model_config = ConfigDict(extra="allow")

    id: str
    project_id: str
    parent_task_id: str | None = None
    title: str
    description: str | None = None
    status: str
    priority: str
    assigned_user_id: str | None = None
    due_at: str | None = None
    created_by: str | None = None
    created_at: str | None = None
    updated_at: str | None = None
    files_scope: Any = None


class TaskDependencyRef(BaseModel):
    model_config = ConfigDict(extra="allow")

    id: str
    depends_on_task_id: str
    dependency_type: str | None = None


class TaskAssignmentRef(BaseModel):
    model_config = ConfigDict(extra="allow")

    id: str
    agent_id: str
    agent_version_id: str | None = None
    assignment_type: str | None = None


class TaskDetail(Task):
    dependencies: list[TaskDependencyRef] | None = None
    assignments: list[TaskAssignmentRef] | None = None
    runs: list[str] | None = None


class TaskDependency(BaseModel):
    id: str
    task_id: str
    depends_on_task_id: str
    dependency_type: str


class TaskAssignment(BaseModel):
    id: str
    task_id: str
    agent_id: str
    agent_version_id: str | None = None
    assignment_type: str


def _iso(value) -> str | None:
    if value is None:
        return None
    if isinstance(value, datetime):
        if value.tzinfo is None:
            value = value.replace(tzinfo=UTC)
        return value.isoformat()
    return str(value)


def _task(row) -> dict:
    return {
        "id": row["id"],
        "project_id": row["project_id"],
        "parent_task_id": row["parent_task_id"],
        "title": row["title"],
        "description": row["description"],
        "status": row["status"],
        "priority": row["priority"],
        "assigned_user_id": row["assigned_user_id"],
        "due_at": _iso(row["due_at"]),
        "created_by": row["created_by"],
        "created_at": _iso(row["created_at"]),
        "updated_at": _iso(row["updated_at"]),
        "files_scope": row["files_scope"] if "files_scope" in row.keys() else None,
    }


def _owned_project(db, tenant_id: str, project_id: str):
    row = db.execute(
        "SELECT id FROM projects WHERE id=? AND tenant_id=?", (project_id, tenant_id)
    ).fetchone()
    if not row:
        raise HTTPException(404, "Project not found")
    return row


# ---------------------------------------------------------------------------
# Project membership
# ---------------------------------------------------------------------------

@router.get(
    "/api/projects/{project_id}/members",
    response_model=list[ProjectMember],
    response_model_exclude_unset=True,
)
def list_project_members(project_id: str, auth=Depends(current_user), db=Depends(get_db)):
    _owned_project(db, auth["tenant"], project_id)
    rows = db.execute(
        "SELECT m.id,m.user_id,m.role,m.created_at,u.email,u.display_name "
        "FROM project_members m JOIN users u ON u.id=m.user_id AND u.tenant_id=m.tenant_id "
        "WHERE m.tenant_id=? AND m.project_id=? ORDER BY m.created_at",
        (auth["tenant"], project_id),
    ).fetchall()
    return [
        {
            "id": row["id"],
            "user_id": row["user_id"],
            "role": row["role"],
            "email": row["email"],
            "display_name": row["display_name"],
            "created_at": _iso(row["created_at"]),
        }
        for row in rows
    ]


@router.post(
    "/api/projects/{project_id}/members",
    status_code=201,
    response_model=ProjectMemberCreated,
    response_model_exclude_unset=True,
)
def add_project_member(
    project_id: str, body: ProjectMemberRequest, auth=Depends(current_user), db=Depends(get_db)
):
    _owned_project(db, auth["tenant"], project_id)
    user = db.execute(
        "SELECT id FROM users WHERE id=? AND tenant_id=? AND status='active'",
        (body.user_id, auth["tenant"]),
    ).fetchone()
    if not user:
        raise HTTPException(404, "User not found")
    member_id = str(uuid.uuid4())
    try:
        db.execute(
            "INSERT INTO project_members(id,tenant_id,project_id,user_id,role,created_by) "
            "VALUES(?,?,?,?,?,?) "
            "ON CONFLICT(tenant_id,project_id,user_id) DO UPDATE SET role=EXCLUDED.role",
            (member_id, auth["tenant"], project_id, body.user_id, body.role, auth["sub"]),
        )
    except Exception as error:
        db.rollback()
        if is_integrity_error(error):
            raise HTTPException(409, "Unable to add project member") from None
        raise
    audit(db, auth, "project.member.add", "project_member", project_id, {"user_id": body.user_id, "role": body.role})
    db.commit()
    return {"project_id": project_id, "user_id": body.user_id, "role": body.role}


@router.delete("/api/projects/{project_id}/members/{user_id}", status_code=204)
def remove_project_member(project_id: str, user_id: str, auth=Depends(current_user), db=Depends(get_db)):
    require_admin(db, auth)
    _owned_project(db, auth["tenant"], project_id)
    db.execute(
        "DELETE FROM project_members WHERE tenant_id=? AND project_id=? AND user_id=?",
        (auth["tenant"], project_id, user_id),
    )
    audit(db, auth, "project.member.remove", "project_member", project_id, {"user_id": user_id})
    db.commit()
    return None


# ---------------------------------------------------------------------------
# Tasks
# ---------------------------------------------------------------------------

@router.get("/api/tasks", response_model=list[Task], response_model_exclude_unset=True)
def list_tasks(
    project_id: str | None = Query(default=None),
    status: str | None = Query(default=None),
    limit: int = Query(default=100, ge=1, le=500),
    auth=Depends(current_user),
    db=Depends(get_db),
):
    clauses = ["tenant_id=?"]
    values: list[object] = [auth["tenant"]]
    if project_id:
        clauses.append("project_id=?")
        values.append(project_id)
    if status:
        clauses.append("status=?")
        values.append(status)
    values.append(limit)
    rows = db.execute(
        "SELECT * FROM tasks WHERE " + " AND ".join(clauses) + " ORDER BY updated_at DESC LIMIT ?",
        tuple(values),
    ).fetchall()
    return [_task(row) for row in rows]


@router.post("/api/tasks", status_code=201, response_model=Task, response_model_exclude_unset=True)
def create_task(body: TaskCreateRequest, auth=Depends(current_user), db=Depends(get_db)):
    _owned_project(db, auth["tenant"], body.project_id)
    if body.parent_task_id:
        parent = db.execute(
            "SELECT id,project_id FROM tasks WHERE id=? AND tenant_id=?",
            (body.parent_task_id, auth["tenant"]),
        ).fetchone()
        if not parent:
            raise HTTPException(404, "Parent task not found")
        if str(parent["project_id"]) != body.project_id:
            raise HTTPException(422, "Parent task belongs to a different project")
    if body.assigned_user_id:
        user = db.execute(
            "SELECT id FROM users WHERE id=? AND tenant_id=? AND status='active'",
            (body.assigned_user_id, auth["tenant"]),
        ).fetchone()
        if not user:
            raise HTTPException(404, "Assigned user not found")
    task_id = str(uuid.uuid4())
    try:
        files_scope = normalize_scope(body.files_scope) if body.files_scope is not None else None
    except FilesScopeError as error:
        raise HTTPException(422, str(error)) from error
    db.execute(
        "INSERT INTO tasks"
        "(id,tenant_id,project_id,parent_task_id,title,description,priority,assigned_user_id,due_at,created_by,files_scope) "
        "VALUES(?,?,?,?,?,?,?,?,?,?,?::jsonb)",
        (
            task_id, auth["tenant"], body.project_id, body.parent_task_id,
            body.title, body.description, body.priority, body.assigned_user_id, body.due_at, auth["sub"],
            json.dumps(files_scope) if files_scope is not None else None,
        ),
    )
    audit(db, auth, "task.create", "task", task_id, {"project_id": body.project_id, "title": body.title})
    db.commit()
    row = db.execute("SELECT * FROM tasks WHERE id=? AND tenant_id=?", (task_id, auth["tenant"])).fetchone()
    return _task(row)


@router.get("/api/tasks/{task_id}", response_model=TaskDetail, response_model_exclude_unset=True)
def get_task(task_id: str, auth=Depends(current_user), db=Depends(get_db)):
    row = db.execute(
        "SELECT * FROM tasks WHERE id=? AND tenant_id=?", (task_id, auth["tenant"])
    ).fetchone()
    if not row:
        raise HTTPException(404, "Task not found")
    view = _task(row)
    view["dependencies"] = db.execute(
        "SELECT id,depends_on_task_id,dependency_type FROM task_dependencies "
        "WHERE tenant_id=? AND task_id=? ORDER BY created_at",
        (auth["tenant"], task_id),
    ).fetchall()
    view["assignments"] = db.execute(
        "SELECT id,agent_id,agent_version_id,assignment_type FROM task_assignments "
        "WHERE tenant_id=? AND task_id=? ORDER BY created_at",
        (auth["tenant"], task_id),
    ).fetchall()
    view["runs"] = [
        str(r["id"])
        for r in db.execute(
            "SELECT id FROM execution_runs WHERE tenant_id=? AND task_id=? ORDER BY created_at DESC",
            (auth["tenant"], task_id),
        ).fetchall()
    ]
    return view


@router.patch("/api/tasks/{task_id}", response_model=Task, response_model_exclude_unset=True)
def update_task(task_id: str, body: TaskUpdateRequest, auth=Depends(current_user), db=Depends(get_db)):
    row = db.execute(
        "SELECT * FROM tasks WHERE id=? AND tenant_id=?", (task_id, auth["tenant"])
    ).fetchone()
    if not row:
        raise HTTPException(404, "Task not found")
    provided = body.model_dump(exclude_unset=True)
    if "files_scope" in provided:
        try:
            scope = provided["files_scope"]
            provided["files_scope"] = json.dumps(normalize_scope(scope)) if scope is not None else None
        except FilesScopeError as error:
            raise HTTPException(422, str(error)) from error
    assignments, values = [], []
    for field in ("title", "description", "status", "priority", "assigned_user_id", "parent_task_id", "due_at"):
        if field in provided:
            assignments.append(f"{field}=?")
            values.append(provided[field])
    if "files_scope" in provided:
        assignments.append("files_scope=?::jsonb")
        values.append(provided["files_scope"])
    if assignments:
        values.extend([task_id, auth["tenant"]])
        db.execute(
            "UPDATE tasks SET " + ", ".join(assignments) + ", updated_at=now() WHERE id=? AND tenant_id=?",
            tuple(values),
        )
    audit(db, auth, "task.update", "task", task_id, {"fields": sorted(provided)})
    db.commit()
    row = db.execute("SELECT * FROM tasks WHERE id=? AND tenant_id=?", (task_id, auth["tenant"])).fetchone()
    return _task(row)


# ---------------------------------------------------------------------------
# Dependencies and assignments
# ---------------------------------------------------------------------------

@router.post(
    "/api/tasks/{task_id}/dependencies",
    status_code=201,
    response_model=TaskDependency,
    response_model_exclude_unset=True,
)
def add_task_dependency(task_id: str, body: TaskDependencyRequest, auth=Depends(current_user), db=Depends(get_db)):
    task = db.execute(
        "SELECT id FROM tasks WHERE id=? AND tenant_id=?", (task_id, auth["tenant"])
    ).fetchone()
    if not task:
        raise HTTPException(404, "Task not found")
    if body.depends_on_task_id == task_id:
        raise HTTPException(422, "A task cannot depend on itself")
    dep = db.execute(
        "SELECT id FROM tasks WHERE id=? AND tenant_id=?",
        (body.depends_on_task_id, auth["tenant"]),
    ).fetchone()
    if not dep:
        raise HTTPException(404, "Dependency task not found")
    dep_id = str(uuid.uuid4())
    try:
        db.execute(
            "INSERT INTO task_dependencies(id,tenant_id,task_id,depends_on_task_id,dependency_type) "
            "VALUES(?,?,?,?,?) "
            "ON CONFLICT(tenant_id,task_id,depends_on_task_id) DO UPDATE SET dependency_type=EXCLUDED.dependency_type",
            (dep_id, auth["tenant"], task_id, body.depends_on_task_id, body.dependency_type),
        )
    except Exception as error:
        db.rollback()
        if is_integrity_error(error):
            raise HTTPException(409, "Unable to add dependency") from None
        raise
    db.commit()
    return {"id": dep_id, "task_id": task_id, "depends_on_task_id": body.depends_on_task_id,
            "dependency_type": body.dependency_type}


@router.delete("/api/tasks/{task_id}/dependencies/{dependency_id}", status_code=204)
def remove_task_dependency(task_id: str, dependency_id: str, auth=Depends(current_user), db=Depends(get_db)):
    db.execute(
        "DELETE FROM task_dependencies WHERE tenant_id=? AND task_id=? AND id=?",
        (auth["tenant"], task_id, dependency_id),
    )
    db.commit()
    return None


@router.post(
    "/api/tasks/{task_id}/assignments",
    status_code=201,
    response_model=TaskAssignment,
    response_model_exclude_unset=True,
)
def add_task_assignment(task_id: str, body: TaskAssignmentRequest, auth=Depends(current_user), db=Depends(get_db)):
    task = db.execute(
        "SELECT id FROM tasks WHERE id=? AND tenant_id=?", (task_id, auth["tenant"])
    ).fetchone()
    if not task:
        raise HTTPException(404, "Task not found")
    agent = db.execute(
        "SELECT id FROM agent_definitions WHERE id=? AND tenant_id=?",
        (body.agent_id, auth["tenant"]),
    ).fetchone()
    if not agent:
        raise HTTPException(404, "Agent not found")
    if body.agent_version_id:
        version = db.execute(
            "SELECT id FROM agent_versions WHERE id=? AND tenant_id=? AND agent_id=?",
            (body.agent_version_id, auth["tenant"], body.agent_id),
        ).fetchone()
        if not version:
            raise HTTPException(404, "Agent version not found for this agent")
    assignment_id = str(uuid.uuid4())
    try:
        db.execute(
            "INSERT INTO task_assignments(id,tenant_id,task_id,agent_id,agent_version_id,assignment_type,created_by) "
            "VALUES(?,?,?,?,?,?,?) "
            "ON CONFLICT(tenant_id,task_id,agent_id,assignment_type) "
            "DO UPDATE SET agent_version_id=EXCLUDED.agent_version_id",
            (assignment_id, auth["tenant"], task_id, body.agent_id, body.agent_version_id,
             body.assignment_type, auth["sub"]),
        )
    except Exception as error:
        db.rollback()
        if is_integrity_error(error):
            raise HTTPException(409, "Unable to add assignment") from None
        raise
    db.commit()
    return {"id": assignment_id, "task_id": task_id, "agent_id": body.agent_id,
            "agent_version_id": body.agent_version_id, "assignment_type": body.assignment_type}


@router.delete("/api/tasks/{task_id}/assignments/{assignment_id}", status_code=204)
def remove_task_assignment(task_id: str, assignment_id: str, auth=Depends(current_user), db=Depends(get_db)):
    db.execute(
        "DELETE FROM task_assignments WHERE tenant_id=? AND task_id=? AND id=?",
        (auth["tenant"], task_id, assignment_id),
    )
    db.commit()
    return None
