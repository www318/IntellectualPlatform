"""Workspace projects.

A project is the grouping unit shared by conversations, runs, workflows and
artifacts. It is deliberately thin: membership and ACL live in the existing
tenant/user model, so a project never becomes a second tenant.
"""
from __future__ import annotations

import re
import uuid

from fastapi import APIRouter, Depends, HTTPException, Query

from services.api.database import get_db, is_integrity_error
from services.api.routers.common import audit, require_admin
from services.api.routers.models import ProjectCreateRequest
from services.api.security import current_user

router = APIRouter()

_SLUG = re.compile(r"^[a-z0-9][a-z0-9-]{1,79}$")


def _public(row) -> dict:
    return {
        "id": row["id"],
        "name": row["name"],
        "slug": row["slug"],
        "description": row["description"],
        "status": row["status"],
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
    }


@router.get("/api/projects")
def list_projects(
    limit: int = Query(default=50, ge=1, le=200),
    auth=Depends(current_user),
    db=Depends(get_db),
):
    rows = db.execute(
        "SELECT id,name,slug,description,status,created_at,updated_at FROM projects "
        "WHERE tenant_id=? ORDER BY updated_at DESC LIMIT ?",
        (auth["tenant"], limit),
    ).fetchall()
    return [_public(row) for row in rows]


@router.post("/api/projects", status_code=201)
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
        "SELECT id,name,slug,description,status,created_at,updated_at FROM projects "
        "WHERE id=? AND tenant_id=?",
        (project_id, auth["tenant"]),
    ).fetchone()
    return _public(row)


@router.get("/api/projects/{project_id}")
def get_project(project_id: str, auth=Depends(current_user), db=Depends(get_db)):
    row = db.execute(
        "SELECT id,name,slug,description,status,created_at,updated_at FROM projects "
        "WHERE id=? AND tenant_id=?",
        (project_id, auth["tenant"]),
    ).fetchone()
    if not row:
        raise HTTPException(404, "Project not found")
    return _public(row)
