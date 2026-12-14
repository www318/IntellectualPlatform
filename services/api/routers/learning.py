"""Learning Loop v1: review candidates distilled from completed Agent runs."""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, ConfigDict

from services.agent_runtime import learning
from services.api.database import get_db
from services.api.routers.common import audit, require_admin
from services.api.routers.models import (
    LearningCandidateRequest,
    LearningDecisionRequest,
    LearningSourceRequest,
    SkillExtractionRequest,
)
from services.api.routers.skills import SkillDetail, create_learned_skill, publish_skill_version
from services.api.security import current_user
from services.skill_learning import evaluation as skill_evaluation
from services.skill_learning import extraction as skill_extraction
from services.skill_learning import sources as source_service

router = APIRouter()


class LearningCandidateView(BaseModel):
    """One ``skill_candidates`` row as built by ``learning._view(row)``."""

    model_config = ConfigDict(extra="allow")

    id: str | None = None
    agent_id: str | None = None
    agent_name: str | None = None
    run_id: str | None = None
    conversation_id: str | None = None
    skill_id: str | None = None
    project_id: str | None = None
    name: str
    description: str
    purpose: str | None = None
    content: str
    failure_handling: str | None = None
    scope: str
    status: str
    score: float = 0
    review_reason: str | None = None
    preconditions: list[Any] | None = None
    steps: list[Any] | None = None
    required_tools: list[Any] | None = None
    expected_outputs: list[Any] | None = None
    evaluation: dict[str, Any] | None = None
    confidence: float = 0
    published_skill_id: str | None = None
    published_version_id: str | None = None
    created_by: str | None = None
    reviewed_by: str | None = None
    created_at: Any = None
    updated_at: Any = None


class LearningCandidateCreated(BaseModel):
    """Response of ``POST /api/learning/candidates``."""

    model_config = ConfigDict(extra="allow")

    candidate: LearningCandidateView
    created: bool


class LearningCandidateSourceView(BaseModel):
    """One ``skill_candidate_sources`` row as built by ``sources._view(row)``."""

    model_config = ConfigDict(extra="allow")

    id: str | None = None
    candidate_id: str | None = None
    source_type: str
    source_id: str | None = None
    project_id: str | None = None
    evidence_ref: str | None = None
    contribution: str | None = None
    created_at: Any = None


class LearningCandidateSourceCreated(BaseModel):
    """Response of ``POST /api/learning/candidates/{id}/sources``."""

    model_config = ConfigDict(extra="allow")

    source: LearningCandidateSourceView
    created: bool


class LearningExtractionCounts(BaseModel):
    """Counts returned by ``skill_extraction.extract_candidates``."""

    model_config = ConfigDict(extra="allow")

    events: int = 0
    projects: int = 0
    candidates: int = 0
    created: int = 0
    sources_added: int = 0
    unchanged: int = 0


class LearningDecisionResult(BaseModel):
    """Reject/request-changes return the candidate; publish returns ``skill``."""

    model_config = ConfigDict(extra="allow")

    candidate: LearningCandidateView | None = None
    skill: SkillDetail | None = None


@router.get("/api/learning/candidates", response_model=list[LearningCandidateView], response_model_exclude_unset=True)
def list_candidates(
    status: str | None = Query(default=None),
    agent_id: str | None = Query(default=None),
    project_id: str | None = Query(default=None),
    limit: int = Query(default=50, ge=1, le=200),
    auth=Depends(current_user),
    db=Depends(get_db),
):
    require_admin(db, auth)
    items = learning.list_candidates(
        db, auth["tenant"], status=status, project_id=project_id, limit=limit,
    )
    if agent_id:
        items = [item for item in items if item.get("agent_id") == agent_id]
    return items


@router.get("/api/learning/candidates/{candidate_id}", response_model=LearningCandidateView, response_model_exclude_unset=True)
def get_candidate(candidate_id: str, auth=Depends(current_user), db=Depends(get_db)):
    require_admin(db, auth)
    candidate = learning.get_candidate(db, auth["tenant"], candidate_id)
    if not candidate:
        raise HTTPException(404, "Learning candidate not found")
    return candidate


@router.post("/api/learning/candidates", status_code=201, response_model=LearningCandidateCreated, response_model_exclude_unset=True)
def create_candidate(
    body: LearningCandidateRequest,
    auth=Depends(current_user),
    db=Depends(get_db),
):
    require_admin(db, auth)
    candidate, created = learning.create_candidate_from_run(
        db, auth["tenant"], body.run_id, auth["sub"],
    )
    if not candidate:
        raise HTTPException(422, "Run must be completed and contain at least one step")
    if created:
        audit(db, auth, "learning.candidate.create", "skill_candidate", candidate["id"], {
            "run_id": body.run_id, "score": candidate["score"],
        })
        db.commit()
    return {"candidate": candidate, "created": created}


@router.post("/api/learning/candidates/extract", response_model=LearningExtractionCounts, response_model_exclude_unset=True)
def extract_candidates(
    body: SkillExtractionRequest,
    auth=Depends(current_user),
    db=Depends(get_db),
):
    """从真实交付事件规则提取候选；重复调用幂等。"""
    require_admin(db, auth)
    if body.project_id:
        project = db.execute(
            "SELECT 1 FROM projects WHERE id=? AND tenant_id=?",
            (body.project_id, auth["tenant"]),
        ).fetchone()
        if not project:
            raise HTTPException(404, "Project not found")
    counts = skill_extraction.extract_candidates(
        db, auth["tenant"], project_id=body.project_id, limit=body.limit,
    )
    audit(db, auth, "learning.candidate.extract", "skill_candidate", "extract", counts)
    db.commit()
    return counts


@router.get("/api/learning/candidates/{candidate_id}/sources", response_model=list[LearningCandidateSourceView], response_model_exclude_unset=True)
def list_candidate_sources(
    candidate_id: str, auth=Depends(current_user), db=Depends(get_db),
):
    require_admin(db, auth)
    candidate = learning.get_candidate(db, auth["tenant"], candidate_id)
    if not candidate:
        raise HTTPException(404, "Learning candidate not found")
    return source_service.list_sources(db, auth["tenant"], candidate_id)


@router.post("/api/learning/candidates/{candidate_id}/sources", status_code=201, response_model=LearningCandidateSourceCreated, response_model_exclude_unset=True)
def add_candidate_source(
    candidate_id: str,
    body: LearningSourceRequest,
    auth=Depends(current_user),
    db=Depends(get_db),
):
    """追加候选来源；重复关联幂等，跨租户/跨项目拒绝。"""
    require_admin(db, auth)
    candidate = learning.get_candidate(db, auth["tenant"], candidate_id)
    if not candidate:
        raise HTTPException(404, "Learning candidate not found")
    try:
        view, created = source_service.add_source(
            db, auth["tenant"], candidate,
            source_type=body.source_type, source_id=body.source_id,
            project_id=body.project_id, evidence_ref=body.evidence_ref,
            contribution=body.contribution,
        )
    except source_service.SourceError as error:
        status = 404 if error.code == "source_not_found" else 422
        raise HTTPException(status, str(error)) from error
    if created:
        audit(db, auth, "learning.candidate.source", "skill_candidate", candidate_id, {
            "source_type": body.source_type, "source_id": body.source_id,
        })
        db.commit()
    return {"source": view, "created": created}


@router.post("/api/learning/candidates/{candidate_id}/evaluate", response_model=LearningCandidateView, response_model_exclude_unset=True)
def evaluate_candidate(candidate_id: str, auth=Depends(current_user), db=Depends(get_db)):
    require_admin(db, auth)
    candidate = learning.get_candidate(db, auth["tenant"], candidate_id)
    if not candidate:
        raise HTTPException(404, "Learning candidate not found")
    result = learning.evaluate_candidate(db, auth["tenant"], candidate_id)
    audit(db, auth, "learning.candidate.evaluate", "skill_candidate", candidate_id, {
        "score": result["score"], "status": result["status"],
    })
    db.commit()
    return result


@router.post("/api/learning/candidates/{candidate_id}/decision", response_model=LearningDecisionResult, response_model_exclude_unset=True)
def decide_candidate(
    candidate_id: str,
    body: LearningDecisionRequest,
    auth=Depends(current_user),
    db=Depends(get_db),
):
    require_admin(db, auth)
    candidate = learning.get_candidate(db, auth["tenant"], candidate_id)
    if not candidate:
        raise HTTPException(404, "Learning candidate not found")
    if candidate["status"] in {"published", "rejected", "changes_requested"}:
        raise HTTPException(409, "Learning candidate has already reached a terminal state")
    decision = body.decision
    if decision in {"rejected", "reject"}:
        db.execute(
            "UPDATE skill_candidates SET status='rejected',review_reason=?,reviewed_by=?,"
            "updated_at=now() WHERE id=? AND tenant_id=?",
            (body.reason[:500], auth["sub"], candidate_id, auth["tenant"]),
        )
        audit(db, auth, "learning.candidate.reject", "skill_candidate", candidate_id, {
            "reason": body.reason,
        })
        db.commit()
        return learning.get_candidate(db, auth["tenant"], candidate_id)
    if decision == "request_changes":
        if candidate["status"] not in {"pending", "evaluated"}:
            raise HTTPException(409, "Only pending or evaluated candidates can request changes")
        db.execute(
            "UPDATE skill_candidates SET status='changes_requested',review_reason=?,reviewed_by=?,"
            "updated_at=now() WHERE id=? AND tenant_id=?",
            (body.reason[:500], auth["sub"], candidate_id, auth["tenant"]),
        )
        audit(db, auth, "learning.candidate.request_changes", "skill_candidate", candidate_id, {
            "reason": body.reason,
        })
        db.commit()
        return learning.get_candidate(db, auth["tenant"], candidate_id)

    if candidate["status"] != "evaluated" or candidate["score"] < learning.PASS_SCORE:
        raise HTTPException(409, "Evaluate the candidate successfully before publishing")
    if float(candidate.get("confidence") or 0.0) < learning.PASS_SCORE:
        raise HTTPException(409, "Candidate confidence is too low to publish")
    scope = body.scope or candidate["scope"]
    tools = candidate.get("required_tools") or []
    preflight = skill_evaluation.preflight(db, auth["tenant"], {
        "name": candidate["name"], "description": candidate["description"],
        "content": candidate["content"], "scope": scope,
        "project_id": candidate.get("project_id"),
        "owner_user_id": auth["sub"] if scope == "personal" else None,
        "agent_id": candidate.get("agent_id") if scope == "agent" else None,
        "required_tools": tools,
    })
    if preflight["verdict"] != "passed":
        raise HTTPException(422, {
            "message": "Skill version failed pre-publish validation",
            "score": preflight["score"],
            "checks": preflight["checks"],
        })
    if candidate.get("skill_id"):
        skill, version_id = publish_skill_version(
            db, auth["tenant"], auth["sub"],
            skill_id=str(candidate["skill_id"]),
            name=candidate["name"], description=candidate["description"],
            content=candidate["content"], scope=scope,
            project_id=candidate.get("project_id"), required_tools=tools,
            change_note=body.reason or "publish learning candidate",
        )
    else:
        skill = create_learned_skill(
            db, auth["tenant"], auth["sub"],
            name=candidate["name"], description=candidate["description"],
            content=candidate["content"], agent_id=candidate["agent_id"],
            scope=scope, project_id=candidate.get("project_id"), required_tools=tools,
        )
        row = db.execute(
            "SELECT id FROM skill_versions WHERE tenant_id=? AND skill_id=? ORDER BY version DESC LIMIT 1",
            (auth["tenant"], skill["id"]),
        ).fetchone()
        version_id = str(row["id"]) if row else None
    db.execute(
        "UPDATE skill_candidates SET status='published',published_skill_id=?,published_version_id=?,"
        "reviewed_by=?,review_reason=?,updated_at=now() WHERE id=? AND tenant_id=?",
        (
            skill["id"], version_id, auth["sub"], body.reason[:500],
            candidate_id, auth["tenant"],
        ),
    )
    audit(db, auth, "learning.candidate.publish", "skill_candidate", candidate_id, {
        "skill_id": skill["id"], "version_id": version_id, "scope": skill["scope"],
        "score": candidate["score"],
    })
    db.commit()
    return {"candidate": learning.get_candidate(db, auth["tenant"], candidate_id), "skill": skill}
