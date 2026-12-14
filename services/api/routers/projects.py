"""Workspace projects.

A project is the grouping unit shared by conversations, runs, workflows and
artifacts. It is deliberately thin: membership and ACL live in the existing
tenant/user model, so a project never becomes a second tenant.
"""
from __future__ import annotations

import re
import uuid
from typing import Any
from urllib.parse import urlsplit

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, ConfigDict

from services.api.database import get_db, is_integrity_error
from services.api.routers.common import audit, require_admin
from services.api.routers.models import (
    ProjectCreateRequest,
    ProjectRepositoryBindRequest,
    ProjectWorkspaceBindRequest,
    ProjectWorkspaceUpdateRequest,
    AgentWorktreeBindRequest,
)
from services.api.security import current_user

router = APIRouter()

_SLUG = re.compile(r"^[a-z0-9][a-z0-9-]{1,79}$")
_WINDOWS_ABSOLUTE = re.compile(r"^[A-Za-z]:[\\/]")
_SCP_REMOTE = re.compile(r"^(?:[^@/:]+@)?(?P<host>[^/:]+):(?P<path>[^?#]+)$")
_LOCAL_REPOSITORY_ID = re.compile(r"^local:[0-9a-f]{16}$")


# --- response models -------------------------------------------------------
# See costs.py for the pattern: extra="allow" plus response_model_exclude_unset
# keeps the wire format byte-for-byte compatible while publishing the shape.


class Project(BaseModel):
    model_config = ConfigDict(extra="allow")

    id: str
    name: str
    slug: str
    description: str | None = None
    status: str
    created_by: str | None = None
    created_at: Any = None
    updated_at: Any = None


class ProjectRepository(BaseModel):
    model_config = ConfigDict(extra="allow")

    id: str
    project_id: str
    provider: str | None = None
    repository_url: str | None = None
    repository_identity: str | None = None
    default_branch: str | None = None
    status: str
    created_at: Any = None
    updated_at: Any = None


class ProjectWorkspace(BaseModel):
    model_config = ConfigDict(extra="allow")

    id: str
    project_id: str
    repository_id: str | None = None
    device_id: str
    local_path: str | None = None
    git_root: str | None = None
    branch: str | None = None
    status: str
    last_verified_at: Any = None
    created_at: Any = None
    updated_at: Any = None


class ProjectWorktree(BaseModel):
    model_config = ConfigDict(extra="allow")

    id: str
    project_id: str
    repository_id: str | None = None
    workspace_id: str | None = None
    task_id: str | None = None
    device_id: str | None = None
    branch: str | None = None
    base_commit: str | None = None
    status: str
    assigned_run_id: str | None = None
    created_at: Any = None


def _public(row) -> dict:
    return {
        "id": row["id"],
        "name": row["name"],
        "slug": row["slug"],
        "description": row["description"],
        "status": row["status"],
        "created_by": row["created_by"],
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
    }


def _repository_public(row) -> dict:
    return {
        "id": row["id"],
        "project_id": row["project_id"],
        "provider": row["provider"],
        "repository_url": row["repository_url"],
        "repository_identity": row["repository_identity"],
        "default_branch": row["default_branch"],
        "status": row["status"],
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
    }


def _workspace_public(row) -> dict:
    return {
        "id": row["id"],
        "project_id": row["project_id"],
        "repository_id": row["repository_id"],
        "device_id": row["device_id"],
        "local_path": row["local_path"],
        "git_root": row["git_root"],
        "branch": row["branch"],
        "status": row["status"],
        "last_verified_at": row["last_verified_at"],
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
    }


def _worktree_public(row) -> dict:
    # Absolute paths remain device-local metadata and are never included in the
    # cross-device Project API representation.
    return {
        "id": row["id"],
        "project_id": row["project_id"],
        "repository_id": row["repository_id"],
        "workspace_id": row["workspace_id"],
        "task_id": row["task_id"],
        "device_id": row["device_id"],
        "branch": row["branch"],
        "base_commit": row["base_commit"],
        "status": row["status"],
        "assigned_run_id": row["assigned_run_id"],
        "created_at": row["created_at"],
    }


def _load_project(db, tenant_id: str, project_id: str):
    row = db.execute(
        "SELECT id,name,slug,description,status,created_by,created_at,updated_at "
        "FROM projects WHERE id=? AND tenant_id=?",
        (project_id, tenant_id),
    ).fetchone()
    if not row:
        raise HTTPException(404, "Project not found")
    return row


def _require_project_write(db, auth, project) -> None:
    """项目创建者可以维护仓库绑定；其他用户需要 admin。"""
    if str(project["created_by"] or "") == str(auth["sub"]):
        return
    require_admin(db, auth)


def _normalise_device_path(value: str, field: str) -> str:
    """设备路径不能直接信任：拒绝相对路径、`..` 与 NUL，并统一分隔符。"""
    path = (value or "").strip()
    if not path or "\x00" in path:
        raise HTTPException(422, f"{field} is empty or contains NUL")
    if len(path) > 4096:
        raise HTTPException(422, f"{field} is too long")
    if not path.startswith("/") and not _WINDOWS_ABSOLUTE.match(path):
        raise HTTPException(422, f"{field} must be an absolute path")
    if ".." in re.split(r"[\\/]", path):
        raise HTTPException(422, f"{field} must not contain '..'")
    normalised = path.replace("\\", "/")
    if len(normalised) > 1:
        normalised = normalised.rstrip("/")
    return normalised


def _validate_workspace_paths(local_path: str, git_root: str) -> tuple[str, str]:
    local = _normalise_device_path(local_path, "local_path")
    root = _normalise_device_path(git_root, "git_root")
    windows = bool(_WINDOWS_ABSOLUTE.match(root))
    compare_local = local.casefold() if windows else local
    compare_root = root.casefold() if windows else root
    if compare_local != compare_root and not compare_local.startswith(f"{compare_root}/"):
        raise HTTPException(422, "local_path must be inside git_root")
    return local, root


def _validate_worktree_path(path: str, git_root: str) -> str:
    normalized = _normalise_device_path(path, "worktree path")
    root = _normalise_device_path(git_root, "git_root")
    windows = bool(_WINDOWS_ABSOLUTE.match(root))
    candidate = normalized.casefold() if windows else normalized
    root_cmp = root.casefold() if windows else root
    parent = root_cmp.rsplit("/", 1)[0] if "/" in root_cmp else ""
    if candidate == root_cmp or candidate.startswith(root_cmp + "/"):
        raise HTTPException(422, "worktree path must be outside the main repository")
    if not parent or not candidate.startswith(parent.rstrip("/") + "/"):
        raise HTTPException(422, "worktree path must stay under the repository parent directory")
    return normalized


def _normalise_repository_url(value: str) -> tuple[str, str]:
    """Strip credentials and transport differences from a Git remote identity."""
    value = value.strip()
    if not value or "\x00" in value or len(value) > 2048:
        raise HTTPException(422, "repository_url is invalid")
    if "://" in value:
        parts = urlsplit(value)
        if parts.scheme.lower() not in {"http", "https", "ssh", "git"} or not parts.hostname:
            raise HTTPException(422, "repository_url must use http(s), ssh or git")
        try:
            port = parts.port
        except ValueError:
            raise HTTPException(422, "repository_url has an invalid port") from None
        host = parts.hostname.lower()
        if ":" in host:
            host = f"[{host}]"
        if port:
            host = f"{host}:{port}"
        path = parts.path.strip("/")
        if not path:
            raise HTTPException(422, "repository_url must include a repository path")
        if path.endswith(".git"):
            path = path[:-4]
        identity = f"{host}/{path}"
        return f"{parts.scheme.lower()}://{host}/{path}", identity

    match = _SCP_REMOTE.fullmatch(value)
    if not match:
        raise HTTPException(422, "repository_url must be a network Git remote")
    host = match.group("host").lower()
    path = match.group("path").strip("/")
    if not path:
        raise HTTPException(422, "repository_url must include a repository path")
    if path.endswith(".git"):
        path = path[:-4]
    identity = f"{host}/{path}"
    return f"ssh://{identity}", identity


@router.get("/api/projects", response_model=list[Project], response_model_exclude_unset=True)
def list_projects(
    limit: int = Query(default=50, ge=1, le=200),
    auth=Depends(current_user),
    db=Depends(get_db),
):
    rows = db.execute(
        "SELECT id,name,slug,description,status,created_by,created_at,updated_at FROM projects "
        "WHERE tenant_id=? ORDER BY updated_at DESC LIMIT ?",
        (auth["tenant"], limit),
    ).fetchall()
    return [_public(row) for row in rows]


@router.post("/api/projects", status_code=201, response_model=Project, response_model_exclude_unset=True)
def create_project(body: ProjectCreateRequest, auth=Depends(current_user), db=Depends(get_db)):
    require_admin(db, auth)
    slug = (body.slug or "").strip().lower()
    if not slug:
        # Chinese project names do not transliterate reliably; a stable random
        # suffix is better than a slug that silently collapses to an empty string.
        slug = f"project-{uuid.uuid4().hex[:8]}"
    if not _SLUG.fullmatch(slug):
        raise HTTPException(422, "slug must match ^[a-z0-9][a-z0-9-]{1,79}$")
    project_id = str(uuid.uuid4())
    try:
        db.execute(
            "INSERT INTO projects(id,tenant_id,name,slug,description,created_by) VALUES(?,?,?,?,?,?)",
            (project_id, auth["tenant"], body.name.strip(), slug, body.description.strip(), auth["sub"]),
        )
    except Exception as error:  # duplicate slug or bad tenant reference
        db.rollback()
        if is_integrity_error(error):
            raise HTTPException(409, "A project with this slug already exists") from None
        raise
    audit(db, auth, "project.created", "project", project_id, {"slug": slug})
    db.commit()
    row = db.execute(
        "SELECT id,name,slug,description,status,created_by,created_at,updated_at FROM projects "
        "WHERE id=? AND tenant_id=?",
        (project_id, auth["tenant"]),
    ).fetchone()
    return _public(row)


@router.get("/api/projects/{project_id}", response_model=Project, response_model_exclude_unset=True)
def get_project(project_id: str, auth=Depends(current_user), db=Depends(get_db)):
    row = _load_project(db, auth["tenant"], project_id)
    return _public(row)


@router.get(
    "/api/projects/{project_id}/repository",
    response_model=ProjectRepository,
    response_model_exclude_unset=True,
)
def get_project_repository(project_id: str, auth=Depends(current_user), db=Depends(get_db)):
    _load_project(db, auth["tenant"], project_id)
    row = db.execute(
        "SELECT id,project_id,provider,repository_url,repository_identity,default_branch,"
        "status,created_at,updated_at FROM project_repositories "
        "WHERE tenant_id=? AND project_id=?",
        (auth["tenant"], project_id),
    ).fetchone()
    if not row:
        raise HTTPException(404, "Project repository is not bound")
    return _repository_public(row)


@router.put(
    "/api/projects/{project_id}/repository",
    response_model=ProjectRepository,
    response_model_exclude_unset=True,
)
def bind_project_repository(
    project_id: str,
    body: ProjectRepositoryBindRequest,
    auth=Depends(current_user),
    db=Depends(get_db),
):
    project = _load_project(db, auth["tenant"], project_id)
    _require_project_write(db, auth, project)
    identity = body.repository_identity.strip()
    if not identity:
        raise HTTPException(422, "repository_identity is required")
    supplied_url = (body.repository_url or "").strip() or None
    if supplied_url:
        url, canonical_identity = _normalise_repository_url(supplied_url)
        if identity != canonical_identity:
            raise HTTPException(422, "repository_identity does not match repository_url")
        identity = canonical_identity
    else:
        url = None
        if not _LOCAL_REPOSITORY_ID.fullmatch(identity):
            raise HTTPException(422, "repository_identity must be a local repository hash when URL is empty")
    branch = body.default_branch.strip() or "main"
    existing = db.execute(
        "SELECT id,repository_identity FROM project_repositories WHERE tenant_id=? AND project_id=?",
        (auth["tenant"], project_id),
    ).fetchone()
    if existing and str(existing["repository_identity"]) != identity:
        raise HTTPException(409, "Unbind the current repository before replacing its identity")
    try:
        if existing:
            db.execute(
                "UPDATE project_repositories SET provider=?,repository_url=?,repository_identity=?,"
                "default_branch=?,status='active',updated_at=now() WHERE tenant_id=? AND id=?",
                (body.provider, url, identity, branch, auth["tenant"], str(existing["id"])),
            )
        else:
            db.execute(
                "INSERT INTO project_repositories(id,tenant_id,project_id,provider,repository_url,"
                "repository_identity,default_branch,created_by) VALUES(?,?,?,?,?,?,?,?)",
                (str(uuid.uuid4()), auth["tenant"], project_id, body.provider, url, identity, branch, auth["sub"]),
            )
    except Exception as error:
        db.rollback()
        if is_integrity_error(error):
            raise HTTPException(409, "This project already has a repository") from None
        raise
    audit(db, auth, "project.repository.bind", "project", project_id,
          {"provider": body.provider, "identity": identity, "default_branch": branch})
    db.commit()
    row = db.execute(
        "SELECT id,project_id,provider,repository_url,repository_identity,default_branch,"
        "status,created_at,updated_at FROM project_repositories "
        "WHERE tenant_id=? AND project_id=?",
        (auth["tenant"], project_id),
    ).fetchone()
    return _repository_public(row)


@router.delete("/api/projects/{project_id}/repository", status_code=204)
def unbind_project_repository(project_id: str, auth=Depends(current_user), db=Depends(get_db)):
    project = _load_project(db, auth["tenant"], project_id)
    _require_project_write(db, auth, project)
    deleted = db.execute(
        "DELETE FROM project_repositories WHERE tenant_id=? AND project_id=?",
        (auth["tenant"], project_id),
    ).rowcount
    if not deleted:
        raise HTTPException(404, "Project repository is not bound")
    audit(db, auth, "project.repository.unbind", "project", project_id, {})
    db.commit()
    return None


@router.get(
    "/api/projects/{project_id}/workspaces",
    response_model=list[ProjectWorkspace],
    response_model_exclude_unset=True,
)
def list_project_workspaces(project_id: str, auth=Depends(current_user), db=Depends(get_db)):
    _load_project(db, auth["tenant"], project_id)
    rows = db.execute(
        "SELECT id,project_id,repository_id,device_id,local_path,git_root,branch,status,"
        "last_verified_at,created_at,updated_at FROM project_workspaces "
        "WHERE tenant_id=? AND project_id=? ORDER BY last_verified_at DESC NULLS LAST, created_at",
        (auth["tenant"], project_id),
    ).fetchall()
    return [_workspace_public(row) for row in rows]


@router.post(
    "/api/projects/{project_id}/workspaces",
    status_code=201,
    response_model=ProjectWorkspace,
    response_model_exclude_unset=True,
)
def bind_project_workspace(
    project_id: str,
    body: ProjectWorkspaceBindRequest,
    auth=Depends(current_user),
    db=Depends(get_db),
):
    project = _load_project(db, auth["tenant"], project_id)
    _require_project_write(db, auth, project)
    repository = db.execute(
        "SELECT id FROM project_repositories WHERE tenant_id=? AND project_id=?",
        (auth["tenant"], project_id),
    ).fetchone()
    if not repository:
        raise HTTPException(409, "Bind a repository before binding a workspace")
    local_path, git_root = _validate_workspace_paths(body.local_path, body.git_root)
    device_id = body.device_id.strip()
    if not device_id:
        raise HTTPException(422, "device_id is required")
    device = db.execute(
        "SELECT id FROM devices WHERE tenant_id=? AND id=? AND status='active'",
        (auth["tenant"], device_id),
    ).fetchone()
    if not device:
        raise HTTPException(404, "Active registered device not found")
    db.execute(
        "INSERT INTO project_workspaces(id,tenant_id,project_id,repository_id,device_id,"
        "local_path,git_root,branch,status,last_verified_at,created_by) "
        "VALUES(?,?,?,?,?,?,?,?,?,now(),?) "
        "ON CONFLICT(tenant_id,project_id,device_id) DO UPDATE SET "
        "repository_id=EXCLUDED.repository_id,local_path=EXCLUDED.local_path,"
        "git_root=EXCLUDED.git_root,branch=EXCLUDED.branch,status=EXCLUDED.status,"
        "last_verified_at=now(),updated_at=now()",
        (
            str(uuid.uuid4()), auth["tenant"], project_id, str(repository["id"]),
            device_id, local_path, git_root, body.branch, body.status, auth["sub"],
        ),
    )
    audit(db, auth, "project.workspace.bind", "project", project_id,
          {"device_id": device_id, "branch": body.branch, "status": body.status})
    db.commit()
    row = db.execute(
        "SELECT id,project_id,repository_id,device_id,local_path,git_root,branch,status,"
        "last_verified_at,created_at,updated_at FROM project_workspaces "
        "WHERE tenant_id=? AND project_id=? AND device_id=?",
        (auth["tenant"], project_id, device_id),
    ).fetchone()
    return _workspace_public(row)


@router.patch(
    "/api/projects/{project_id}/workspaces/{workspace_id}",
    response_model=ProjectWorkspace,
    response_model_exclude_unset=True,
)
def verify_project_workspace(
    project_id: str,
    workspace_id: str,
    body: ProjectWorkspaceUpdateRequest,
    auth=Depends(current_user),
    db=Depends(get_db),
):
    project = _load_project(db, auth["tenant"], project_id)
    _require_project_write(db, auth, project)
    existing = db.execute(
        "SELECT id,local_path,git_root FROM project_workspaces "
        "WHERE tenant_id=? AND project_id=? AND id=?",
        (auth["tenant"], project_id, workspace_id),
    ).fetchone()
    if not existing:
        raise HTTPException(404, "Workspace not found")
    local_path = body.local_path if body.local_path is not None else existing["local_path"]
    git_root = body.git_root if body.git_root is not None else existing["git_root"]
    local_path, git_root = _validate_workspace_paths(local_path, git_root)
    db.execute(
        "UPDATE project_workspaces SET local_path=?,git_root=?,branch=COALESCE(?,branch),"
        "status=COALESCE(?,status),last_verified_at=now(),updated_at=now() "
        "WHERE tenant_id=? AND project_id=? AND id=?",
        (local_path, git_root, body.branch, body.status, auth["tenant"], project_id, workspace_id),
    )
    audit(db, auth, "project.workspace.verify", "project", project_id,
          {"workspace_id": workspace_id, "status": body.status})
    db.commit()
    row = db.execute(
        "SELECT id,project_id,repository_id,device_id,local_path,git_root,branch,status,"
        "last_verified_at,created_at,updated_at FROM project_workspaces "
        "WHERE tenant_id=? AND project_id=? AND id=?",
        (auth["tenant"], project_id, workspace_id),
    ).fetchone()
    return _workspace_public(row)


@router.delete("/api/projects/{project_id}/workspaces/{workspace_id}", status_code=204)
def unbind_project_workspace(
    project_id: str,
    workspace_id: str,
    auth=Depends(current_user),
    db=Depends(get_db),
):
    project = _load_project(db, auth["tenant"], project_id)
    _require_project_write(db, auth, project)
    deleted = db.execute(
        "DELETE FROM project_workspaces WHERE tenant_id=? AND project_id=? AND id=?",
        (auth["tenant"], project_id, workspace_id),
    ).rowcount
    if not deleted:
        raise HTTPException(404, "Workspace not found")
    audit(db, auth, "project.workspace.unbind", "project", project_id,
          {"workspace_id": workspace_id})
    db.commit()
    return None


@router.get(
    "/api/projects/{project_id}/worktrees",
    response_model=list[ProjectWorktree],
    response_model_exclude_unset=True,
)
def list_project_worktrees(project_id: str, task_id: str | None = None,
                           auth=Depends(current_user), db=Depends(get_db)):
    _load_project(db, auth["tenant"], project_id)
    sql = (
        "SELECT id,project_id,repository_id,workspace_id,task_id,device_id,branch,base_commit,"
        "status,assigned_run_id,created_at FROM agent_worktrees "
        "WHERE tenant_id=? AND project_id=?"
    )
    params: list[object] = [auth["tenant"], project_id]
    if task_id:
        sql += " AND task_id=?"
        params.append(task_id)
    rows = db.execute(sql + " ORDER BY created_at DESC", tuple(params)).fetchall()
    return [_worktree_public(row) for row in rows]


@router.post(
    "/api/projects/{project_id}/worktrees",
    status_code=201,
    response_model=ProjectWorktree,
    response_model_exclude_unset=True,
)
def bind_project_worktree(project_id: str, body: AgentWorktreeBindRequest,
                          auth=Depends(current_user), db=Depends(get_db)):
    project = _load_project(db, auth["tenant"], project_id)
    _require_project_write(db, auth, project)
    task = db.execute(
        "SELECT id,project_id,files_scope FROM tasks WHERE id=? AND tenant_id=?",
        (body.task_id, auth["tenant"]),
    ).fetchone()
    if not task:
        raise HTTPException(404, "Task not found")
    if str(task["project_id"]) != project_id:
        raise HTTPException(422, "Task belongs to a different project")
    if not task["files_scope"]:
        raise HTTPException(409, "Configure the Task files_scope before binding a Worktree")
    repository = db.execute(
        "SELECT id FROM project_repositories WHERE tenant_id=? AND project_id=?",
        (auth["tenant"], project_id),
    ).fetchone()
    if not repository:
        raise HTTPException(409, "Project has no repository bound")
    workspace = db.execute(
        "SELECT id,device_id,git_root,status FROM project_workspaces "
        "WHERE tenant_id=? AND project_id=? AND repository_id=? AND id=?",
        (auth["tenant"], project_id, repository["id"], body.workspace_id),
    ).fetchone()
    if not workspace:
        raise HTTPException(404, "Workspace not found for this project")
    if str(workspace["device_id"]) != body.device_id:
        raise HTTPException(422, "Workspace and Worktree must belong to the same device")
    if str(workspace["status"]) not in {"active", "dirty"}:
        raise HTTPException(409, "Workspace is not available")
    device = db.execute(
        "SELECT id FROM devices WHERE tenant_id=? AND id=? AND status='active'",
        (auth["tenant"], body.device_id),
    ).fetchone()
    if not device:
        raise HTTPException(404, "Active registered device not found")
    path = _validate_worktree_path(body.path, workspace["git_root"])
    branch = body.branch.strip()
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._/-]{0,199}", branch) or ".." in branch.split("/"):
        raise HTTPException(422, "branch name is invalid")
    worktree_id = str(uuid.uuid4())
    try:
        db.execute(
            "INSERT INTO agent_worktrees(id,tenant_id,project_id,repository_id,workspace_id,task_id,"
            "device_id,branch,path,base_commit,status,created_by) VALUES(?,?,?,?,?,?,?,?,?,?,'ready',?)",
            (worktree_id, auth["tenant"], project_id, repository["id"], body.workspace_id,
             body.task_id, body.device_id, branch, path, body.base_commit.lower(), auth["sub"]),
        )
    except Exception as error:
        db.rollback()
        if is_integrity_error(error):
            raise HTTPException(409, "Worktree is already bound or its project context is invalid") from None
        raise
    audit(db, auth, "agent.worktree.bind", "agent_worktree", worktree_id,
          {"project_id": project_id, "task_id": body.task_id, "device_id": body.device_id,
           "branch": branch})
    db.commit()
    row = db.execute(
        "SELECT id,project_id,repository_id,workspace_id,task_id,device_id,branch,base_commit,"
        "status,assigned_run_id,created_at FROM agent_worktrees WHERE tenant_id=? AND id=?",
        (auth["tenant"], worktree_id),
    ).fetchone()
    return _worktree_public(row)


@router.delete("/api/projects/{project_id}/worktrees/{worktree_id}", status_code=204)
def unbind_unused_project_worktree(project_id: str, worktree_id: str,
                                   auth=Depends(current_user), db=Depends(get_db)):
    """Remove only an unused ready binding; execution history remains immutable."""
    project = _load_project(db, auth["tenant"], project_id)
    _require_project_write(db, auth, project)
    row = db.execute(
        "SELECT status,assigned_run_id FROM agent_worktrees "
        "WHERE tenant_id=? AND project_id=? AND id=?",
        (auth["tenant"], project_id, worktree_id),
    ).fetchone()
    if not row:
        raise HTTPException(404, "Worktree not found")
    references = db.execute(
        "SELECT 1 FROM agent_team_tasks WHERE tenant_id=? AND worktree_id=? LIMIT 1",
        (auth["tenant"], worktree_id),
    ).fetchone()
    if str(row["status"]) != "ready" or row["assigned_run_id"] or references:
        raise HTTPException(409, "Only an unused ready Worktree can be unbound")
    db.execute("DELETE FROM agent_worktrees WHERE tenant_id=? AND id=?", (auth["tenant"], worktree_id))
    audit(db, auth, "agent.worktree.unbind", "agent_worktree", worktree_id,
          {"project_id": project_id})
    db.commit()
    return None
