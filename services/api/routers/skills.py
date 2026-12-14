"""Skill Engine: scoped skills with append-only versions and preview."""
from __future__ import annotations

import json
import re
import uuid
from datetime import UTC, datetime
from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict, Field

from services.agent_runtime import skills as skill_service
from services.api import skill_package
from services.api.database import get_db, is_integrity_error
from services.api.routers.common import audit, require_admin
from services.api.routers.models import (
    SkillCreateRequest,
    SkillImportRequest,
    SkillPackageRequest,
    SkillPreviewRequest,
    SkillRollbackRequest,
    SkillUpdateRequest,
)
from services.api.security import current_user
from services.skill_learning import effectiveness, evaluation, versioning

router = APIRouter()


# --- response models -------------------------------------------------------
# FastAPI publishes an empty schema for handlers that return plain dicts, so
# the generated TypeScript client gets no type. The models below mirror the
# keys the handlers actually return; ``extra="allow"`` plus
# ``response_model_exclude_unset`` keeps the wire format exactly as before.


class SkillSummary(BaseModel):
    """One skill head row as built by ``_view(row)``."""

    model_config = ConfigDict(extra="allow")

    id: str
    name: str
    description: str
    enabled: bool
    version: int
    scope: str
    status: str
    source: str
    owner_user_id: str | None = None
    agent_id: str | None = None
    department_id: str | None = None
    project_id: str | None = None
    owner_email: str | None = None
    agent_name: str | None = None
    department_name: str | None = None
    reviewed_at: Any = None
    created_at: Any = None
    updated_at: Any = None


class SkillDetail(SkillSummary):
    """A skill head row including its body (``_view(row, with_content=True)``)."""

    content: str


class SkillListResponse(BaseModel):
    model_config = ConfigDict(extra="allow")

    scope: str
    master_enabled: bool
    skills: list[SkillSummary]


class SkillExportItem(BaseModel):
    model_config = ConfigDict(extra="allow")

    name: str
    description: str
    content: str
    enabled: bool
    scope: str
    status: str
    owner_user_id: str | None = None
    agent_id: str | None = None
    department_id: str | None = None
    version: int


class SkillExportResponse(BaseModel):
    model_config = ConfigDict(extra="allow")

    exported_at: str
    skills: list[SkillExportItem]


class SkillEffectivenessWindow(BaseModel):
    model_config = ConfigDict(extra="allow")

    days: int
    from_: str = Field(alias="from")
    to: str


class SkillEffectivenessFilters(BaseModel):
    model_config = ConfigDict(extra="allow")

    project_id: str | None = None
    agent_id: str | None = None
    skill_id: str | None = None
    limit_runs: int


class SkillEffectivenessAttribution(BaseModel):
    model_config = ConfigDict(extra="allow")

    mode: str
    unit: str
    causal_claim: bool
    exposure_is_not_usage: bool
    min_sample: int
    notes: list[str]


class SkillEffectivenessMetrics(BaseModel):
    model_config = ConfigDict(extra="allow")

    runs: int
    terminal_runs: int
    completed: int
    failed: int
    completed_rate: float | None = None
    failure_rate: float | None = None
    sufficient_sample: bool
    avg_tokens: float | None = None
    tokens_covered_runs: int
    avg_duration_ms: float | None = None
    duration_ms_p50: float | None = None
    tool_error_rate: float | None = None
    tool_steps: int
    tool_errors: int
    avg_approvals: float | None = None


class SkillEffectivenessBaseline(SkillEffectivenessMetrics):
    definition: str


class SkillEffectivenessDeltas(BaseModel):
    model_config = ConfigDict(extra="allow")

    completed_rate: float | None = None
    avg_tokens: float | None = None
    avg_duration_ms: float | None = None
    tool_error_rate: float | None = None


class SkillEffectivenessItem(SkillEffectivenessMetrics):
    skill_id: str
    name: str
    version: int
    content_digest: str
    exposures: int
    deltas_vs_baseline: SkillEffectivenessDeltas


class SkillEffectivenessUncounted(BaseModel):
    model_config = ConfigDict(extra="allow")

    runs: int
    runs_without_snapshot: int
    invalid_snapshots: int
    runs_without_usage: int
    non_terminal_runs: int


class SkillEffectivenessResponse(BaseModel):
    model_config = ConfigDict(extra="allow")

    generated_at: str
    window: SkillEffectivenessWindow
    filters: SkillEffectivenessFilters
    attribution: SkillEffectivenessAttribution
    baseline: SkillEffectivenessBaseline
    skills: list[SkillEffectivenessItem]
    uncounted: SkillEffectivenessUncounted


class SkillExposure(BaseModel):
    model_config = ConfigDict(extra="allow")

    skill_id: str
    name: str
    version: int
    content_digest: str
    pinned: bool


class SkillEffectivenessRun(BaseModel):
    model_config = ConfigDict(extra="allow")

    run_id: str
    agent_id: str | None = None
    project_id: str | None = None
    status: str
    terminal: bool
    created_at: str | None = None
    duration_ms: float | None = None
    tokens: int | None = None
    tool_steps: int | None = None
    tool_errors: int | None = None
    approval_count: int
    resume_count: int
    snapshot_present: bool
    skills: list[SkillExposure]


class SkillEvaluation(BaseModel):
    """One ``skill_version_evaluations`` row as built by ``evaluation._view``."""

    model_config = ConfigDict(extra="allow")

    id: str
    tenant_id: str | None = None
    skill_id: str | None = None
    version_id: str | None = None
    version: int
    content_hash: str
    verdict: str
    score: float
    checks: dict[str, Any]
    evaluator_id: str | None = None
    note: str
    created_at: Any = None


class SkillVersion(BaseModel):
    """A ``skill_versions`` row as built by ``_version_view``."""

    model_config = ConfigDict(extra="allow")

    id: str
    tenant_id: str | None = None
    skill_id: str | None = None
    version: int
    name: str
    description: str
    content: str
    enabled: bool
    scope: str
    project_id: str | None = None
    owner_user_id: str | None = None
    agent_id: str | None = None
    department_id: str | None = None
    status: str
    source: str
    change_note: str
    created_by: str | None = None
    created_at: Any = None
    content_hash: str
    parent_version_id: str | None = None
    validation_status: str
    required_tools: list[str]
    latest_evaluation: SkillEvaluation | None = None


class SkillImportResponse(BaseModel):
    model_config = ConfigDict(extra="allow")

    created: int
    updated: int
    skipped: int


class SkillPreviewMatch(BaseModel):
    model_config = ConfigDict(extra="allow")

    id: str
    name: str
    description: str
    scope: str
    version: int
    score: int


class SkillPreviewResponse(BaseModel):
    model_config = ConfigDict(extra="allow")

    master_enabled: bool
    matches: list[SkillPreviewMatch]


class SkillPackagePreviewFile(BaseModel):
    model_config = ConfigDict(extra="allow")

    path: str
    bytes: int
    sha256: str


class SkillPackagePreview(BaseModel):
    model_config = ConfigDict(extra="allow")

    valid: bool
    errors: list[str]
    warnings: list[str]
    name: str
    display_name: str
    description: str
    version: int
    body: str
    content_chars: int
    truncated: bool
    context_budget: int
    files: list[SkillPackagePreviewFile]
    total_bytes: int
    package_digest: str
    unknown_fields: list[str]
    manifest: dict[str, Any]


class SkillPackageCreated(BaseModel):
    model_config = ConfigDict(extra="allow")

    id: str
    name: str
    description: str
    version: int
    scope: str
    status: str
    enabled: bool
    source: str
    package_digest: str | None = None


class SkillPackageImportResponse(SkillPackagePreview):
    skill: SkillPackageCreated


_LIST_COLUMNS = (
    "d.id,d.name,d.description,d.enabled,d.version,d.scope,d.project_id,d.owner_user_id,"
    "d.agent_id,d.department_id,d.status,d.source,d.reviewed_at,d.created_at,d.updated_at"
)

_SCOPE_TARGET = (
    "u.email AS owner_email,a.name AS agent_name,dept.name AS department_name "
    "FROM skill_definitions d "
    "LEFT JOIN users u ON u.id=d.owner_user_id AND u.tenant_id=d.tenant_id "
    "LEFT JOIN agent_definitions a ON a.id=d.agent_id AND a.tenant_id=d.tenant_id "
    "LEFT JOIN departments dept ON dept.id=d.department_id AND dept.tenant_id=d.tenant_id "
)


def _load(db, tenant_id: str, skill_id: str):
    row = db.execute(
        f"SELECT d.*,{_SCOPE_TARGET}WHERE d.id=? AND d.tenant_id=?",
        (skill_id, tenant_id),
    ).fetchone()
    if not row:
        raise HTTPException(404, "Skill not found")
    return row


def _view(row, with_content: bool = False) -> dict:
    view = {
        "id": str(row["id"]),
        "name": row["name"],
        "description": row["description"],
        "enabled": bool(row["enabled"]),
        "version": int(row["version"]),
        "scope": row["scope"],
        "status": row["status"],
        "source": row["source"],
        "owner_user_id": str(row["owner_user_id"]) if row["owner_user_id"] else None,
        "agent_id": str(row["agent_id"]) if row["agent_id"] else None,
        "department_id": str(row["department_id"]) if row["department_id"] else None,
        "project_id": str(row["project_id"]) if row["project_id"] else None,
        "owner_email": row["owner_email"],
        "agent_name": row["agent_name"],
        "department_name": row["department_name"],
        "reviewed_at": row["reviewed_at"],
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
    }
    if with_content:
        view["content"] = row["content"]
    return view


def _resolve_targets(
    db,
    tenant_id: str,
    actor_id: str,
    scope: str,
    owner_user_id: str | None,
    agent_id: str | None,
    department_id: str | None,
    project_id: str | None = None,
) -> tuple[str | None, str | None, str | None]:
    owner_user_id = (owner_user_id or "").strip() or None
    agent_id = (agent_id or "").strip() or None
    department_id = (department_id or "").strip() or None
    if scope == "personal":
        owner_user_id = owner_user_id or actor_id
        row = db.execute(
            "SELECT 1 FROM users WHERE id=? AND tenant_id=?", (owner_user_id, tenant_id)
        ).fetchone()
        if not row:
            raise HTTPException(422, "owner_user_id is not a user of this tenant")
        return owner_user_id, None, None
    if scope == "agent":
        row = db.execute(
            "SELECT 1 FROM agent_definitions WHERE id=? AND tenant_id=?",
            (agent_id, tenant_id),
        ).fetchone()
        if not agent_id or not row:
            raise HTTPException(422, "agent_id is not an Agent of this tenant")
        return None, agent_id, None
    if scope == "department":
        row = db.execute(
            "SELECT 1 FROM departments WHERE id=? AND tenant_id=?",
            (department_id, tenant_id),
        ).fetchone()
        if not department_id or not row:
            raise HTTPException(422, "department_id is not a department of this tenant")
        return None, None, department_id
    if scope in {"enterprise", "public"}:
        return None, None, None
    if scope == "project":
        if not _resolve_project(db, tenant_id, project_id):
            raise HTTPException(422, "project scope requires project_id")
        return None, None, None
    raise HTTPException(422, "unsupported skill scope")


def _resolve_project(db, tenant_id: str, project_id: str | None) -> str | None:
    value = (project_id or "").strip() or None
    if value is None:
        return None
    row = db.execute(
        "SELECT 1 FROM projects WHERE id=? AND tenant_id=?", (value, tenant_id)
    ).fetchone()
    if not row:
        raise HTTPException(422, "project_id is not a project of this tenant")
    return value


def _snapshot(db, tenant_id: str, row, change_note: str, actor_id: str) -> str:
    """追加不可变版本并写入内容指纹/父版本/验证状态。"""
    return versioning.snapshot(
        db, tenant_id, row, change_note=change_note, actor_id=actor_id,
    )


def _same(current, description: str, content: str, enabled: bool, scope: str,
          owner_user_id, agent_id, department_id, status: str, project_id=None) -> bool:
    return (
        current["description"] == description
        and current["content"] == content
        and bool(current["enabled"]) == enabled
        and current["scope"] == scope
        and str(current["owner_user_id"] or "") == str(owner_user_id or "")
        and str(current["agent_id"] or "") == str(agent_id or "")
        and str(current["department_id"] or "") == str(department_id or "")
        and str(current["project_id"] or "") == str(project_id or "")
        and current["status"] == status
    )


def create_learned_skill(
    db,
    tenant_id: str,
    actor_id: str,
    *,
    name: str,
    description: str,
    content: str,
    agent_id: str | None,
    scope: str = "agent",
    project_id: str | None = None,
    required_tools: list[str] | None = None,
) -> dict:
    """Publish one reviewed learning candidate as a normal skill row."""
    base = re.sub(r"[^a-zA-Z0-9._-]+", "-", name.strip().lower()).strip("-_") or "learned-skill"
    base = base[:110]
    if scope == "agent" and not agent_id:
        scope = "enterprise"
    if scope not in {"agent", "enterprise", "project"}:
        raise HTTPException(422, "learned skills can only be agent, enterprise or project scoped")
    project = _resolve_project(db, tenant_id, project_id) if scope == "project" else None
    if scope == "project" and not project:
        raise HTTPException(422, "project scope requires project_id")
    manifest_json = None
    tools = sorted({str(item).strip() for item in (required_tools or []) if str(item).strip()})
    if tools:
        manifest_json = json.dumps(
            {"required_tools": tools}, ensure_ascii=False, sort_keys=True,
        )
    existing = db.execute(
        "SELECT 1 FROM skill_definitions WHERE tenant_id=? AND name=?", (tenant_id, base)
    ).fetchone()
    name = base if not existing else f"{base}-{uuid.uuid4().hex[:6]}"
    skill_id = str(uuid.uuid4())
    db.execute(
        "INSERT INTO skill_definitions(id,tenant_id,name,description,content,enabled,scope,"
        "project_id,agent_id,status,source,manifest_json,created_by) "
        "VALUES(?,?,?,?,?,TRUE,?,?,?,'published','learned',?,?)",
        (
            skill_id, tenant_id, name, description[:500], content, scope, project,
            agent_id, manifest_json, actor_id,
        ),
    )
    row = _load(db, tenant_id, skill_id)
    _snapshot(db, tenant_id, row, "published from learning candidate", actor_id)
    return _view(row, with_content=True)


def publish_skill_version(
    db,
    tenant_id: str,
    actor_id: str,
    *,
    skill_id: str,
    name: str,
    description: str,
    content: str,
    scope: str,
    project_id: str | None = None,
    required_tools: list[str] | None = None,
    change_note: str = "",
) -> tuple[dict, str]:
    """把审核通过的内容写成已有技能的新版本；绝不原地修改历史版本。"""
    current = _load(db, tenant_id, skill_id)
    if str(current["status"]) == "archived":
        raise HTTPException(409, "Archived skills cannot receive new versions")
    if scope == "agent" and not current["agent_id"]:
        raise HTTPException(422, "agent scope requires an agent binding")
    project = _resolve_project(db, tenant_id, project_id) if scope == "project" else None
    if scope == "project" and not project:
        raise HTTPException(422, "project scope requires project_id")
    manifest_json = None
    if required_tools is not None:
        tools = sorted({str(item).strip() for item in required_tools if str(item).strip()})
        manifest_json = json.dumps({"required_tools": tools}, ensure_ascii=False, sort_keys=True)
    version = int(current["version"]) + 1
    db.execute(
        "UPDATE skill_definitions SET name=?,description=?,content=?,scope=?,project_id=?,"
        "status='published',manifest_json=COALESCE(?,manifest_json),version=?,updated_at=now() "
        "WHERE id=? AND tenant_id=?",
        (
            name, description[:500], content, scope, project, manifest_json, version,
            skill_id, tenant_id,
        ),
    )
    row = _load(db, tenant_id, skill_id)
    version_id = _snapshot(
        db, tenant_id, row, change_note or f"publish candidate as v{version}", actor_id,
    )
    return _view(row, with_content=True), version_id


def _version_view(row, latest_evaluation: dict | None = None) -> dict:
    item = dict(row)
    for key in ("id", "project_id", "parent_version_id", "owner_user_id", "agent_id",
                "department_id", "created_by"):
        item[key] = str(item[key]) if item.get(key) else None
    tools = item.get("required_tools") or []
    if isinstance(tools, str):
        try:
            tools = json.loads(tools)
        except ValueError:
            tools = []
    item["required_tools"] = tools if isinstance(tools, list) else []
    if latest_evaluation is not None:
        item["latest_evaluation"] = latest_evaluation
    return item


@router.get("/api/skills", response_model=SkillListResponse, response_model_exclude_unset=True)
def list_skills(auth=Depends(current_user), db=Depends(get_db)):
    """当前租户的全部技能配置；``master_enabled`` 是运行时总开关。"""
    require_admin(db, auth)
    rows = db.execute(
        f"SELECT {_LIST_COLUMNS},u.email AS owner_email,a.name AS agent_name,"
        "dept.name AS department_name FROM skill_definitions d "
        "LEFT JOIN users u ON u.id=d.owner_user_id AND u.tenant_id=d.tenant_id "
        "LEFT JOIN agent_definitions a ON a.id=d.agent_id AND a.tenant_id=d.tenant_id "
        "LEFT JOIN departments dept ON dept.id=d.department_id AND dept.tenant_id=d.tenant_id "
        "WHERE d.tenant_id=? ORDER BY d.name",
        (auth["tenant"],),
    ).fetchall()
    return {
        "scope": "tenant",
        "master_enabled": skill_service.enabled(),
        "skills": [_view(row) for row in rows],
    }


@router.post(
    "/api/skills", status_code=201,
    response_model=SkillDetail, response_model_exclude_unset=True,
)
def create_skill(body: SkillCreateRequest, auth=Depends(current_user), db=Depends(get_db)):
    require_admin(db, auth)
    owner, agent, department = _resolve_targets(
        db, auth["tenant"], auth["sub"], body.scope, body.owner_user_id, body.agent_id,
        body.department_id, body.project_id,
    )
    project = _resolve_project(db, auth["tenant"], body.project_id) if body.scope == "project" else None
    skill_id = str(uuid.uuid4())
    reviewed_at = datetime.now(UTC) if body.scope == "public" and body.status == "published" else None
    try:
        db.execute(
            "INSERT INTO skill_definitions(id,tenant_id,name,description,content,enabled,scope,"
            "owner_user_id,agent_id,department_id,project_id,status,source,reviewed_at,reviewed_by,created_by) "
            "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (
                skill_id, auth["tenant"], body.name, body.description, body.content, body.enabled,
                body.scope, owner, agent, department, project, body.status, "manual",
                reviewed_at, auth["sub"] if reviewed_at else None, auth["sub"],
            ),
        )
        row = _load(db, auth["tenant"], skill_id)
        _snapshot(db, auth["tenant"], row, body.change_note or "initial version", auth["sub"])
        audit(db, auth, "skill.create", "skill", skill_id, {
            "scope": body.scope, "status": body.status, "version": 1,
        })
        db.commit()
    except Exception as error:
        db.rollback()
        if is_integrity_error(error):
            raise HTTPException(409, "Skill name already exists in this tenant") from error
        raise
    return _view(row, with_content=True)


@router.get("/api/skills/export", response_model=SkillExportResponse, response_model_exclude_unset=True)
def export_skills(auth=Depends(current_user), db=Depends(get_db)):
    """Portable JSON export of the current head of every skill."""
    require_admin(db, auth)
    rows = db.execute(
        "SELECT name,description,content,enabled,scope,status,owner_user_id,agent_id,"
        "department_id,version FROM skill_definitions WHERE tenant_id=? ORDER BY name",
        (auth["tenant"],),
    ).fetchall()
    return {
        "exported_at": datetime.now(UTC).isoformat(),
        "skills": [
            {
                **{key: row[key] for key in (
                    "name", "description", "content", "enabled", "scope", "status",
                    "owner_user_id", "agent_id", "department_id", "version",
                )},
                "owner_user_id": str(row["owner_user_id"]) if row["owner_user_id"] else None,
                "agent_id": str(row["agent_id"]) if row["agent_id"] else None,
                "department_id": str(row["department_id"]) if row["department_id"] else None,
            }
            for row in rows
        ],
    }


@router.get(
    "/api/skills/effectiveness",
    response_model=SkillEffectivenessResponse, response_model_exclude_unset=True,
)
def skill_effectiveness(
    days: int = 30,
    project_id: str | None = None,
    agent_id: str | None = None,
    skill_id: str | None = None,
    limit_runs: int = 5000,
    auth=Depends(current_user),
    db=Depends(get_db),
):
    """观察性指标：技能曝光后的 Run 结果，不作因果归因。"""
    require_admin(db, auth)
    return effectiveness.observe(
        db, auth["tenant"], days=days, project_id=project_id, agent_id=agent_id,
        skill_id=skill_id, limit_runs=limit_runs,
    )


@router.get(
    "/api/skills/effectiveness/runs",
    response_model=list[SkillEffectivenessRun], response_model_exclude_unset=True,
)
def skill_effectiveness_runs(
    days: int = 30,
    project_id: str | None = None,
    agent_id: str | None = None,
    skill_id: str | None = None,
    limit: int = 100,
    auth=Depends(current_user),
    db=Depends(get_db),
):
    """Run 级追溯：某次运行曝光了哪个技能版本。"""
    require_admin(db, auth)
    return effectiveness.observe_runs(
        db, auth["tenant"], days=days, project_id=project_id, agent_id=agent_id,
        skill_id=skill_id, limit=limit,
    )


@router.get("/api/skills/{skill_id}", response_model=SkillDetail, response_model_exclude_unset=True)
def get_skill(skill_id: str, auth=Depends(current_user), db=Depends(get_db)):
    require_admin(db, auth)
    return _view(_load(db, auth["tenant"], skill_id), with_content=True)


@router.get(
    "/api/skills/{skill_id}/versions",
    response_model=list[SkillVersion], response_model_exclude_unset=True,
)
def list_skill_versions(skill_id: str, auth=Depends(current_user), db=Depends(get_db)):
    require_admin(db, auth)
    _load(db, auth["tenant"], skill_id)
    rows = db.execute(
        "SELECT id,version,name,description,content,enabled,scope,project_id,owner_user_id,agent_id,"
        "department_id,status,source,change_note,created_by,created_at,"
        "content_hash,parent_version_id,validation_status,required_tools "
        "FROM skill_versions WHERE tenant_id=? AND skill_id=? ORDER BY version DESC",
        (auth["tenant"], skill_id),
    ).fetchall()
    return [_version_view(row) for row in rows]


@router.get(
    "/api/skills/{skill_id}/versions/{version}",
    response_model=SkillVersion, response_model_exclude_unset=True,
)
def get_skill_version(
    skill_id: str, version: int, auth=Depends(current_user), db=Depends(get_db),
):
    require_admin(db, auth)
    _load(db, auth["tenant"], skill_id)
    row = db.execute(
        "SELECT * FROM skill_versions WHERE tenant_id=? AND skill_id=? AND version=?",
        (auth["tenant"], skill_id, version),
    ).fetchone()
    if not row:
        raise HTTPException(404, "Skill version not found")
    latest = evaluation.latest_for_version(db, auth["tenant"], skill_id, version)
    return _version_view(row, latest)


@router.post(
    "/api/skills/{skill_id}/versions/{version}/evaluate",
    response_model=SkillEvaluation, response_model_exclude_unset=True,
)
def evaluate_skill_version(
    skill_id: str, version: int, auth=Depends(current_user), db=Depends(get_db),
):
    """复验一个不可变版本；追加验证记录，不回写版本。"""
    require_admin(db, auth)
    _load(db, auth["tenant"], skill_id)
    try:
        report = evaluation.evaluate_version(
            db, auth["tenant"], skill_id, version,
            evaluator_id=auth["sub"], note="manual re-evaluation",
        )
    except LookupError as error:
        raise HTTPException(404, "Skill version not found") from error
    audit(db, auth, "skill.version.evaluate", "skill_version", f"{skill_id}:{version}", {
        "verdict": report["verdict"], "score": report["score"],
    })
    db.commit()
    return report


@router.get(
    "/api/skills/{skill_id}/versions/{version}/evaluations",
    response_model=list[SkillEvaluation], response_model_exclude_unset=True,
)
def list_skill_version_evaluations(
    skill_id: str,
    version: int,
    limit: int = 50,
    auth=Depends(current_user),
    db=Depends(get_db),
):
    require_admin(db, auth)
    _load(db, auth["tenant"], skill_id)
    return evaluation.list_evaluations(
        db, auth["tenant"], skill_id, version, limit=limit,
    )


@router.patch("/api/skills/{skill_id}", response_model=SkillDetail, response_model_exclude_unset=True)
def update_skill(skill_id: str, body: SkillUpdateRequest, auth=Depends(current_user), db=Depends(get_db)):
    """局部更新；任何字段变化都会生成新的不可变版本。"""
    require_admin(db, auth)
    current = _load(db, auth["tenant"], skill_id)
    fields = body.model_dump(exclude_unset=True)
    name = fields.get("name") or current["name"]
    description = current["description"] if fields.get("description") is None else fields["description"]
    content = fields.get("content") or current["content"]
    enabled = bool(current["enabled"]) if fields.get("enabled") is None else bool(fields["enabled"])
    scope = fields.get("scope") or current["scope"]
    status = fields.get("status") or current["status"]
    project_value = fields.get("project_id", current["project_id"])
    project = _resolve_project(db, auth["tenant"], project_value) if project_value else None
    owner, agent, department = _resolve_targets(
        db, auth["tenant"], auth["sub"], scope,
        fields.get("owner_user_id", current["owner_user_id"]),
        fields.get("agent_id", current["agent_id"]),
        fields.get("department_id", current["department_id"]),
        project_value,
    )
    if _same(current, description, content, enabled, scope, owner, agent, department, status, project):
        return _view(current, with_content=True)
    reviewed_at = current["reviewed_at"]
    reviewed_by = current["reviewed_by"]
    if scope == "public" and status == "published":
        if not reviewed_at:
            reviewed_at = datetime.now(UTC)
            reviewed_by = auth["sub"]
    elif scope != "public":
        reviewed_at = None
        reviewed_by = None
    version = int(current["version"]) + 1
    try:
        db.execute(
            "UPDATE skill_definitions SET name=?,description=?,content=?,enabled=?,scope=?,"
            "owner_user_id=?,agent_id=?,department_id=?,project_id=?,status=?,reviewed_at=?,reviewed_by=?,"
            "version=?,updated_at=now() WHERE id=? AND tenant_id=?",
            (
                name, description, content, enabled, scope, owner, agent, department, project,
                status, reviewed_at, reviewed_by, version, skill_id, auth["tenant"],
            ),
        )
        row = _load(db, auth["tenant"], skill_id)
        _snapshot(db, auth["tenant"], row, body.change_note or f"update to v{version}", auth["sub"])
        audit(db, auth, "skill.update", "skill", skill_id, {
            "version": version, "fields": sorted(fields),
        })
        db.commit()
    except Exception as error:
        db.rollback()
        if is_integrity_error(error):
            raise HTTPException(409, "Skill name already exists in this tenant") from error
        raise
    return _view(row, with_content=True)


@router.post(
    "/api/skills/{skill_id}/rollback",
    response_model=SkillDetail, response_model_exclude_unset=True,
)
def rollback_skill(
    skill_id: str,
    body: SkillRollbackRequest,
    auth=Depends(current_user),
    db=Depends(get_db),
):
    """Restore a snapshot as a new head version; history is never overwritten."""
    require_admin(db, auth)
    current = _load(db, auth["tenant"], skill_id)
    target = db.execute(
        "SELECT * FROM skill_versions WHERE tenant_id=? AND skill_id=? AND version=?",
        (auth["tenant"], skill_id, body.version),
    ).fetchone()
    if not target:
        raise HTTPException(404, "Skill version not found")
    scope = target["scope"]
    project = _resolve_project(db, auth["tenant"], target["project_id"])
    owner, agent, department = _resolve_targets(
        db, auth["tenant"], auth["sub"], scope,
        target["owner_user_id"], target["agent_id"], target["department_id"],
        target["project_id"],
    )
    version = int(current["version"]) + 1
    reviewed_at = datetime.now(UTC) if scope == "public" and target["status"] == "published" else None
    try:
        db.execute(
            "UPDATE skill_definitions SET name=?,description=?,content=?,enabled=?,scope=?,"
            "owner_user_id=?,agent_id=?,department_id=?,project_id=?,status=?,source=?,"
            "reviewed_at=?,reviewed_by=?,version=?,updated_at=now() WHERE id=? AND tenant_id=?",
            (
                target["name"], target["description"], target["content"], bool(target["enabled"]),
                scope, owner, agent, department, project, target["status"], target["source"],
                reviewed_at, auth["sub"] if reviewed_at else None, version, skill_id, auth["tenant"],
            ),
        )
        row = _load(db, auth["tenant"], skill_id)
        _snapshot(db, auth["tenant"], row, body.change_note or f"rollback to v{body.version}", auth["sub"])
        audit(db, auth, "skill.rollback", "skill", skill_id, {
            "from_version": int(current["version"]), "to_version": body.version, "new_version": version,
        })
        db.commit()
    except Exception as error:
        db.rollback()
        if is_integrity_error(error):
            raise HTTPException(409, "Skill name already exists in this tenant") from error
        raise
    return _view(row, with_content=True)


@router.post("/api/skills/import", response_model=SkillImportResponse, response_model_exclude_unset=True)
def import_skills(body: SkillImportRequest, auth=Depends(current_user), db=Depends(get_db)):
    """Idempotent import: identical head skills are skipped, changes create versions."""
    require_admin(db, auth)
    created = updated = skipped = 0
    names: set[str] = set()
    try:
        for item in body.skills:
            if item.name in names:
                raise HTTPException(422, f"duplicate skill name in import: {item.name}")
            names.add(item.name)
            project = _resolve_project(db, auth["tenant"], item.project_id) if item.project_id else None
            owner, agent, department = _resolve_targets(
                db, auth["tenant"], auth["sub"], item.scope,
                item.owner_user_id, item.agent_id, item.department_id, item.project_id,
            )
            existing = db.execute(
                "SELECT * FROM skill_definitions WHERE tenant_id=? AND name=?",
                (auth["tenant"], item.name),
            ).fetchone()
            if existing is None:
                skill_id = str(uuid.uuid4())
                db.execute(
                    "INSERT INTO skill_definitions(id,tenant_id,name,description,content,enabled,scope,"
                    "owner_user_id,agent_id,department_id,project_id,status,source,created_by) "
                    "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,'imported',?)",
                    (
                        skill_id, auth["tenant"], item.name, item.description, item.content,
                        item.enabled, item.scope, owner, agent, department, project,
                        item.status, auth["sub"],
                    ),
                )
                row = _load(db, auth["tenant"], skill_id)
                _snapshot(db, auth["tenant"], row, item.change_note or "imported", auth["sub"])
                created += 1
                continue
            if _same(
                existing, item.description, item.content, item.enabled, item.scope,
                owner, agent, department, item.status, project,
            ):
                skipped += 1
                continue
            version = int(existing["version"]) + 1
            db.execute(
                "UPDATE skill_definitions SET description=?,content=?,enabled=?,scope=?,"
                "owner_user_id=?,agent_id=?,department_id=?,project_id=?,status=?,version=?,updated_at=now() "
                "WHERE id=? AND tenant_id=?",
                (
                    item.description, item.content, item.enabled, item.scope, owner, agent,
                    department, project, item.status, version, existing["id"], auth["tenant"],
                ),
            )
            row = _load(db, auth["tenant"], str(existing["id"]))
            _snapshot(db, auth["tenant"], row, item.change_note or "imported update", auth["sub"])
            updated += 1
        audit(db, auth, "skill.import", "skill", "import", {
            "created": created, "updated": updated, "skipped": skipped,
        })
        db.commit()
    except Exception as error:
        db.rollback()
        if isinstance(error, HTTPException):
            raise
        if is_integrity_error(error):
            raise HTTPException(409, "Skill import conflicts with an existing skill") from error
        raise
    return {"created": created, "updated": updated, "skipped": skipped}


@router.post("/api/skills/preview", response_model=SkillPreviewResponse, response_model_exclude_unset=True)
def preview_skills(body: SkillPreviewRequest, auth=Depends(current_user), db=Depends(get_db)):
    """Show which visible skills would be injected for a question."""
    require_admin(db, auth)
    skills = skill_service.load_skills(db, auth["tenant"], auth["sub"], body.agent_id)
    ranked = skill_service.rank_skills(skills, body.question, body.limit)
    return {
        "master_enabled": skill_service.enabled(),
        "matches": [
            {
                "id": skill.id, "name": skill.name, "description": skill.description,
                "scope": skill.scope, "version": skill.version, "score": score,
            }
            for score, skill in ranked
        ],
    }


@router.delete("/api/skills/{skill_id}", status_code=204)
def delete_skill(skill_id: str, auth=Depends(current_user), db=Depends(get_db)):
    require_admin(db, auth)
    _load(db, auth["tenant"], skill_id)
    db.execute("DELETE FROM skill_definitions WHERE id=? AND tenant_id=?", (skill_id, auth["tenant"]))
    audit(db, auth, "skill.delete", "skill", skill_id, {})
    db.commit()


@router.post(
    "/api/skills/package/preview",
    response_model=SkillPackagePreview, response_model_exclude_unset=True,
)
def preview_skill_package(body: SkillPackageRequest, auth=Depends(current_user)):
    """解析本地 SKILL.md 技能包，只返回清单与校验结果，不写库。"""
    return skill_package.preview([item.model_dump() for item in body.files])


@router.post(
    "/api/skills/package/import", status_code=201,
    response_model=SkillPackageImportResponse, response_model_exclude_unset=True,
)
def import_skill_package(
    body: SkillPackageRequest,
    auth=Depends(current_user),
    db=Depends(get_db),
):
    """导入已通过预览的技能包；企业/部门/Agent 作用域仍要求管理员。"""
    parsed = skill_package.preview([item.model_dump() for item in body.files])
    if not parsed["valid"]:
        raise HTTPException(422, "；".join(parsed["errors"]))
    scope = body.scope
    if scope != "personal":
        require_admin(db, auth)
    owner, agent, department = _resolve_targets(
        db, auth["tenant"], auth["sub"], scope,
        auth["sub"] if scope == "personal" else body.owner_user_id,
        body.agent_id, body.department_id,
    )
    existing = db.execute(
        "SELECT 1 FROM skill_definitions WHERE tenant_id=? AND name=?",
        (auth["tenant"], parsed["name"]),
    ).fetchone()
    if existing:
        raise HTTPException(409, "Skill name already exists")
    try:
        created = skill_package.create_skill(
            db, auth["tenant"], auth["sub"], parsed,
            scope=scope, status=body.status, enabled=body.enabled,
            owner_user_id=owner, agent_id=agent, department_id=department,
            change_note=body.change_note,
        )
        audit(db, auth, "skill.package.import", "skill", created["id"], {
            "package_digest": parsed["package_digest"],
            "files": len(parsed["files"]),
            "scope": scope,
        })
        db.commit()
    except Exception as error:
        db.rollback()
        if is_integrity_error(error):
            raise HTTPException(409, "Skill name already exists") from error
        raise
    return {**parsed, "skill": created}
