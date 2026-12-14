"""IPX Context Engine Phase 6：记忆/事实治理 API 与 internal 管理面。

候选审批（approve/reject）、冲突裁决（dispute/resolve）、别名建议确认是
人工治理面，全部要求租户管理员；``/internal/context/*`` 走六元组 HMAC 签名
（``services/api.internal_auth``：Method/Path/Timestamp/Nonce/BodyHash/Tenant，
含防重放），给服务间调用用。执行租户一律取**签名内租户**，body 里的
tenant_id 仅作绑定校验，不参与授权。
"""
from __future__ import annotations

from typing import Any, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel, ConfigDict, Field
from starlette.concurrency import run_in_threadpool

from services.api import memory_governance
from services.api.database import get_db
from services.api.entity_resolution import discover_alias_pairs
from services.api.routers.common import audit, require_admin
from services.api.security import current_user
from services.experience import candidates as experience_candidates

router = APIRouter()


class CandidateDecisionRequest(BaseModel):
    approve: bool
    note: str = Field(default="", max_length=500)


class ExperienceExtractionRequest(BaseModel):
    """从 experience_events 规则提取经验候选；只读结构化证据，不调用模型。"""

    limit: int = Field(default=500, ge=1, le=5000)


class ConflictResolutionRequest(BaseModel):
    resolution: Literal["keep_a", "keep_b", "keep_both", "retracted"]
    note: str = Field(default="", max_length=500)


class AliasSuggestionRequest(BaseModel):
    alias: str = Field(min_length=2, max_length=200)
    entity_id: str = Field(min_length=1, max_length=64)
    source_document_id: UUID | None = None


class InternalExtractRequest(BaseModel):
    tenant_id: str = Field(min_length=1, max_length=64)
    content: str = Field(min_length=1, max_length=200_000)
    document_id: str = Field(min_length=1, max_length=64)
    default_from: str | None = None


class InternalEnqueueRequest(BaseModel):
    tenant_id: str = Field(min_length=1, max_length=64)
    user_id: str = Field(min_length=1, max_length=64)
    run_id: str = Field(min_length=1, max_length=64)
    agent_id: str | None = None
    conversation_id: str | None = None
    model_profile_id: str | None = None


def _signed_context(
    request: Request, raw_body: bytes, *, claimed_tenant: str | None
) -> tuple["object", "object"]:
    """内部端点统一验证闸门。

    验证顺序：签名→时间戳→nonce→服务身份→租户授权。返回 ``(ContextAccess,
    db)``；访问上下文来自**签名租户**（服务身份 ``internal``，``user_id`` 记
    录签名里的服务名），body 里的 tenant_id 只参与绑定校验。连接以签名租户
    建立并已设置 PostgreSQL RLS 上下文。失败一律 403。

    对「签名已验真后的拒绝」（重放/未知服务/租户不一致）记安全审计——此时
    身份可信；纯签名/时间戳失败不记（未认证流量不落审计，防日志投毒）。
    """
    from services.api import database
    from services.api import internal_auth
    from services.api.audit_log import record_security_event
    from services.api.context_access import ContextAccess

    try:
        signed_tenant, nonce, identity = internal_auth.begin_verification(
            request.method,
            request.url.path,
            tenant_id="",
            body=raw_body,
            headers=request.headers,
        )
    except internal_auth.InternalAuthError as error:
        raise HTTPException(403, f"forbidden: {error.reason}") from None
    db = database.connect(signed_tenant)
    try:
        internal_auth.claim_nonce(
            db,
            tenant_id=signed_tenant,
            method=request.method,
            path=request.url.path,
            nonce=nonce,
        )
        internal_auth.authorize_service(identity)
        internal_auth.authorize_tenant(signed_tenant, claimed_tenant)
    except internal_auth.InternalAuthError as error:
        record_security_event(
            db,
            tenant_id=signed_tenant,
            event=f"internal_{error.reason}",
            outcome="denied",
            actor=f"svc:{identity.agent_id}",
            detail={
                "path": request.url.path,
                "method": request.method,
                "claimed_tenant": str(claimed_tenant or ""),
            },
        )
        db.close()
        raise HTTPException(403, f"forbidden: {error.reason}") from None
    except Exception:
        db.close()
        raise
    return (
        ContextAccess.service(signed_tenant, source="internal",
                              service_name=identity.agent_id),
        db,
    )




# --- response models -------------------------------------------------------
# See services/api/routers/runs.py for the convention: ``extra="allow"`` plus
# ``response_model_exclude_unset=True`` keeps the wire format unchanged while
# publishing a named schema. Timestamps stay ``Any``; rows are converted with
# ``_view_candidate`` which stringifies identifier columns.


class FactCandidate(BaseModel):
    model_config = ConfigDict(extra="allow")

    id: str
    tenant_id: str
    subject: str
    predicate: str
    object: str
    valid_from: Any = None
    valid_to: Any = None
    confidence: float
    extractor: str
    model: str = ""
    source_document_id: str | None = None
    source_conversation_id: str | None = None
    source_run_id: str | None = None
    quote: str = ""
    dedupe_hash: str
    status: str
    decided_by: str | None = None
    decided_at: Any = None
    decision_note: str = ""
    promoted_fact_id: str | None = None
    created_at: Any = None


class MemoryCandidate(BaseModel):
    model_config = ConfigDict(extra="allow")

    id: str
    tenant_id: str
    user_id: str | None = None
    agent_id: str | None = None
    conversation_id: str | None = None
    run_id: str | None = None
    kind: str
    content: str
    content_hash: str
    confidence: float
    extractor: str
    model: str = ""
    dedupe_hash: str
    status: str
    decided_by: str | None = None
    decided_at: Any = None
    decision_note: str = ""
    promoted_memory_id: str | None = None
    created_at: Any = None
    project_id: str | None = None
    source_session_id: str | None = None
    scope: str = "user"


class FactConflict(BaseModel):
    model_config = ConfigDict(extra="allow")

    id: str
    tenant_id: str
    fact_a_id: str | None = None
    fact_b_id: str | None = None
    conflict_key: str = ""
    conflict_type: str = "value"
    status: str
    resolution: str = ""
    resolved_by: str | None = None
    resolved_at: Any = None
    note: str = ""
    created_at: Any = None
    # Present only in the list endpoint (joined entity names).
    subject_a: str | None = None
    subject_b: str | None = None
    object_a: str | None = None
    object_b: str | None = None


class CandidateExtractionCounts(BaseModel):
    model_config = ConfigDict(extra="allow")

    events: int
    lessons: int
    inserted: int
    duplicates: int
    skipped_no_owner: int


class ConflictDetectionResult(BaseModel):
    model_config = ConfigDict(extra="allow")

    opened: int


class AliasSuggestion(BaseModel):
    model_config = ConfigDict(extra="allow")

    alias: str
    alias_entity_id: str
    entity_id: str
    entity_name: str


class AliasAccepted(BaseModel):
    model_config = ConfigDict(extra="allow")

    alias: str
    entity_id: str


class FactsExtractionResult(BaseModel):
    model_config = ConfigDict(extra="allow")

    written: int


class ExtractionEnqueueResult(BaseModel):
    model_config = ConfigDict(extra="allow")

    queued: bool
    event_type: str


# ------------------------------------------------------------- 候选审批


@router.get("/api/context/candidates/facts", response_model=list[FactCandidate], response_model_exclude_unset=True)
def list_fact_candidates(
    status: str = Query(default="pending", pattern="^(pending|approved|rejected)$"),
    limit: int = Query(default=50, ge=1, le=200),
    auth=Depends(current_user),
    db=Depends(get_db),
):
    require_admin(db, auth)
    return memory_governance.list_fact_candidates(db, auth["tenant"], status=status, limit=limit)


@router.post("/api/context/candidates/facts/{candidate_id}/decision", response_model=FactCandidate, response_model_exclude_unset=True)
def decide_fact_candidate(
    candidate_id: str,
    body: CandidateDecisionRequest,
    auth=Depends(current_user),
    db=Depends(get_db),
):
    require_admin(db, auth)
    try:
        result = memory_governance.decide_fact_candidate(
            db, auth["tenant"], candidate_id,
            approve=body.approve, decided_by=auth["sub"], note=body.note,
        )
    except LookupError:
        raise HTTPException(404, "fact candidate not found") from None
    except ValueError as error:
        raise HTTPException(409, str(error)) from None
    audit(db, auth, "context.candidate.decide", "fact_candidate", candidate_id, {
        "approve": body.approve,
    })
    db.commit()
    return result


@router.get("/api/context/candidates/memories", response_model=list[MemoryCandidate], response_model_exclude_unset=True)
def list_memory_candidates(
    status: str = Query(default="pending", pattern="^(pending|approved|rejected)$"),
    user_id: str | None = None,
    limit: int = Query(default=50, ge=1, le=200),
    auth=Depends(current_user),
    db=Depends(get_db),
):
    require_admin(db, auth)
    return memory_governance.list_memory_candidates(
        db, auth["tenant"], user_id=user_id, status=status, limit=limit,
    )


@router.post("/api/context/candidates/extract", response_model=CandidateExtractionCounts, response_model_exclude_unset=True)
def extract_experience_candidates(
    body: ExperienceExtractionRequest,
    auth=Depends(current_user),
    db=Depends(get_db),
):
    """从真实执行证据规则提取经验候选；重复调用幂等。"""
    require_admin(db, auth)
    counts = experience_candidates.extract_and_persist(
        db, auth["tenant"], limit=body.limit,
    )
    audit(db, auth, "context.candidate.extract", "memory_candidate", "extract", counts)
    db.commit()
    return counts


@router.post("/api/context/candidates/memories/{candidate_id}/decision", response_model=MemoryCandidate, response_model_exclude_unset=True)
def decide_memory_candidate(
    candidate_id: str,
    body: CandidateDecisionRequest,
    auth=Depends(current_user),
    db=Depends(get_db),
):
    require_admin(db, auth)
    try:
        result = memory_governance.decide_memory_candidate(
            db, auth["tenant"], candidate_id,
            approve=body.approve, decided_by=auth["sub"], note=body.note,
        )
    except LookupError:
        raise HTTPException(404, "memory candidate not found") from None
    except ValueError as error:
        raise HTTPException(409, str(error)) from None
    audit(db, auth, "context.candidate.decide", "memory_candidate", candidate_id, {
        "approve": body.approve,
    })
    db.commit()
    return result


# ------------------------------------------------------------- 冲突裁决


@router.get("/api/context/conflicts", response_model=list[FactConflict], response_model_exclude_unset=True)
def list_conflicts(
    status: str = Query(default="open", pattern="^(open|resolved|ignored)$"),
    limit: int = Query(default=50, ge=1, le=200),
    auth=Depends(current_user),
    db=Depends(get_db),
):
    require_admin(db, auth)
    return memory_governance.list_fact_conflicts(db, auth["tenant"], status=status, limit=limit)


@router.post("/api/context/conflicts/detect", response_model=ConflictDetectionResult, response_model_exclude_unset=True)
def detect_conflicts(auth=Depends(current_user), db=Depends(get_db)):
    require_admin(db, auth)
    opened = memory_governance.detect_fact_conflicts(db, auth["tenant"])
    return {"opened": opened}


@router.post("/api/context/conflicts/{conflict_id}/dispute", response_model=FactConflict, response_model_exclude_unset=True)
def dispute_conflict(conflict_id: str, auth=Depends(current_user), db=Depends(get_db)):
    require_admin(db, auth)
    try:
        result = memory_governance.mark_conflict_disputed(db, auth["tenant"], conflict_id)
    except LookupError:
        raise HTTPException(404, "fact conflict not found") from None
    except ValueError as error:
        raise HTTPException(409, str(error)) from None
    audit(db, auth, "context.conflict.dispute", "fact_conflict", conflict_id, {})
    db.commit()
    return result


@router.post("/api/context/conflicts/{conflict_id}/resolution", response_model=FactConflict, response_model_exclude_unset=True)
def resolve_conflict(
    conflict_id: str,
    body: ConflictResolutionRequest,
    auth=Depends(current_user),
    db=Depends(get_db),
):
    require_admin(db, auth)
    try:
        result = memory_governance.resolve_fact_conflict(
            db, auth["tenant"], conflict_id,
            resolution=body.resolution, resolved_by=auth["sub"], note=body.note,
        )
    except LookupError:
        raise HTTPException(404, "fact conflict not found") from None
    except ValueError as error:
        raise HTTPException(409, str(error)) from None
    audit(db, auth, "context.conflict.resolve", "fact_conflict", conflict_id, {
        "resolution": body.resolution,
    })
    db.commit()
    return result


# ------------------------------------------------------------- 别名建议


@router.get("/api/context/entities/alias-suggestions", response_model=list[AliasSuggestion], response_model_exclude_unset=True)
def alias_suggestions(
    limit: int = Query(default=20, ge=1, le=100),
    auth=Depends(current_user),
    db=Depends(get_db),
):
    require_admin(db, auth)
    return discover_alias_pairs(db, auth["tenant"], limit=limit)


@router.post("/api/context/entities/alias-suggestions", status_code=201, response_model=AliasAccepted, response_model_exclude_unset=True)
def accept_alias_suggestion(
    body: AliasSuggestionRequest,
    auth=Depends(current_user),
    db=Depends(get_db),
):
    from services.api.context_facts import add_alias

    require_admin(db, auth)
    try:
        add_alias(
            db, auth["tenant"], body.entity_id, body.alias,
            source_document_id=body.source_document_id,
        )
    except (LookupError, ValueError) as error:
        raise HTTPException(422, str(error)) from None
    audit(db, auth, "context.alias.accept", "entity", body.entity_id, {"alias": body.alias})
    return {"alias": body.alias, "entity_id": body.entity_id}


# ------------------------------------------------------------- internal 管理面


@router.post("/internal/context/facts/extract", response_model=FactsExtractionResult, response_model_exclude_unset=True)
async def internal_extract_facts(body: InternalExtractRequest, request: Request):
    """服务间触发规则抽取（文档/事件流水线的补跑入口）。"""
    raw_body = await request.body()

    def _extract() -> dict:
        """验签建连与抽取入库的同步段（含 ``connect()``，一次线程切换跑完）。"""
        access, db = _signed_context(request, raw_body, claimed_tenant=body.tenant_id)
        from datetime import UTC, datetime

        from services.api.context_facts import extract_and_store

        default_from = None
        if body.default_from:
            try:
                default_from = datetime.fromisoformat(body.default_from.replace("Z", "+00:00"))
                if default_from.tzinfo is None:
                    default_from = default_from.replace(tzinfo=UTC)
            except ValueError:
                db.close()
                raise HTTPException(422, "default_from must be ISO-8601") from None
        try:
            written = extract_and_store(
                db, access.tenant_id, body.document_id, body.content,
                default_from=default_from,
            )
        finally:
            db.close()
        return {"written": written}

    return await run_in_threadpool(_extract)


@router.post("/internal/context/extractions", status_code=202, response_model=ExtractionEnqueueResult, response_model_exclude_unset=True)
async def internal_enqueue_extraction(body: InternalEnqueueRequest, request: Request):
    """服务间登记抽取任务（outbox 可靠管道）。"""
    raw_body = await request.body()

    def _enqueue() -> dict:
        """验签建连与任务登记的同步段（含 ``connect()``，一次线程切换跑完）。"""
        access, db = _signed_context(request, raw_body, claimed_tenant=body.tenant_id)
        try:
            queued = memory_governance.enqueue_extraction_job(
                access.tenant_id, body.run_id,
                user_id=body.user_id, agent_id=body.agent_id,
                conversation_id=body.conversation_id,
                model_profile_id=body.model_profile_id, db=db,
            )
            if not queued:
                raise HTTPException(503, "extraction enqueue failed")
            db.commit()
        finally:
            db.close()
        return {"queued": True, "event_type": memory_governance.EXTRACTION_EVENT_TYPE}

    return await run_in_threadpool(_enqueue)
