"""IPX AI Change Review：多 Agent 审查会话 API。

路径放在 `/api/change-reviews/sessions/*`，与 V094 的单批审阅接口共存：
V094 负责「一次模型调用」，这里负责「一次完整的多 Agent 审查」。
"""
from __future__ import annotations

import asyncio
import json
import threading
import uuid
from datetime import UTC
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field
from starlette.concurrency import run_in_threadpool

from services.api import database
from services.api.change_review_contracts import (
    AmendFindingResponse,
    AnalysisBatchCreated,
    AnalysisBatchExecuted,
    ChangeReviewDigest,
    ConflictArbitration,
    ConflictDetailResponse,
    ConflictGroupRecord,
    ConflictHumanDecisionResponse,
    ConflictHumanReviewPacket,
    ConflictHumanReviewQueue,
    ConflictResolutionRun,
    CreateSessionResponse,
    DecisionDetailResponse,
    DecisionRecord,
    DecisionRunRecord,
    DecisionValidationHistoryResponse,
    DeliveryAuthorizationHistory,
    DeliveryAuthorizationResponse,
    DeliveryApplyHistory,
    DeliveryApplyPlan,
    DeliveryApplyRecord,
    DeliveryApplyRequest,
    DeliveryApplyResponse,
    DeliveryApplyFileResult,
    DeliveryCommitHistory,
    DeliveryCommitRecord,
    DeliveryCommitRequest,
    DeliveryCommitResponse,
    DeliveryAudit,
    DeliveryCleanupRequest,
    DeliveryCleanupResponse,
    DeliveryRecoveryPlan,
    DeliveryRecoveryRequest,
    DeliveryRecoveryResponse,
    DeliveryCiRecord,
    DeliveryCiRequest,
    DeliveryCiResponse,
    DeliveryMergeRecord,
    DeliveryMergeRequest,
    DeliveryMergeResponse,
    DeliveryGateView,
    FeedbackResponse,
    FindingRecord,
    FindingSnapshotRecord,
    HumanReviewQueue,
    ReviewAssignment,
    ReviewDetailResponse,
    ReviewHistoryResponse,
    ReviewQueueResponse,
    ReviewReport,
    SessionCosts,
    SessionDiff,
    SessionEventFrame,
    SessionRecord,
    SessionReport,
    StartSessionResponse,
    SubmitVerdictResponse,
    ValidateDecisionResponse,
    ValidateDecisionRunResponse,
    AgentRecord,
)
from services.api.database import get_db
from services.api.routers.common import audit
from services.api.security import current_user
from services.change_review.analysis_batch import (
    AnalysisBatchError,
    auto_validate_decision_run,
    create_analysis_batch,
    execute_analysis_batch,
    resolve_batch_conflicts,
)
from services.change_review.conflict_resolution import human_review as conflict_human_review
from services.change_review.delivery import service as delivery_service
from services.change_review.delivery import apply as delivery_apply
from services.change_review.delivery import commit as delivery_commit
from services.change_review.delivery import recovery as delivery_recovery
from services.change_review.delivery import exceptions as delivery_apply_exceptions
from services.change_review.delivery.exceptions import DeliveryError
from services.change_review.conflict.persistence import load_groups as load_conflict_groups
from services.change_review.conflict_arbiter import (
    ConflictArbitrationError,
    arbitrate,
    list_arbitrations,
)
from services.change_review.finding_versions import append_version, list_versions
from services.change_review.human_review import service as human_review_service
from services.change_review.human_review.exceptions import HumanReviewError
from services.change_review.reviewer.exceptions import ReviewerError
from services.change_review.schemas import VersionConflictError
from services.change_review.service import (
    build_report,
    build_review_report,
    execute_review,
    mark_review_failed,
    prepare_review,
    run_review,
)
from services.model_gateway.client import get_chat_client

router = APIRouter()

FEEDBACK_DECISIONS = {"accepted", "rejected", "corrected", "needs_review"}


class SessionRequest(BaseModel):
    digest_id: str = Field(min_length=1, max_length=64)
    strategy: str = Field(default="full", max_length=32)
    team_id: str | None = Field(default=None, max_length=64)
    options: dict[str, Any] = Field(default_factory=dict)
    #: 只冻结输入、不执行模型；客户端随后用 POST .../start 启动并订阅 SSE。
    defer_execution: bool = Field(default=False, alias="deferExecution")

    model_config = {"populate_by_name": True}


class AnalysisBatchRequest(BaseModel):
    model_profile_id: str = Field(default="", max_length=64, alias="modelProfileId")
    reviewer_agent_version_id: str | None = Field(
        default=None, max_length=64, alias="reviewerAgentVersionId"
    )
    budget_tokens: int | None = Field(default=None, ge=1, le=2_000_000, alias="budgetTokens")

    model_config = {"populate_by_name": True}


class ArbitrationRequest(BaseModel):
    action: str = Field(min_length=1, max_length=24)
    rationale: str = Field(min_length=1, max_length=2000)
    expected_version: int = Field(ge=1, alias="expectedVersion")
    canonical_finding_id: str | None = Field(
        default=None, max_length=64, alias="canonicalFindingId"
    )

    model_config = {"populate_by_name": True}



class FeedbackRequest(BaseModel):
    decision: str = Field(min_length=1, max_length=24)
    note: str = Field(default="", max_length=2000)


class FindingAmendRequest(BaseModel):
    expected_version: int = Field(ge=1)
    changes: dict[str, Any] = Field(default_factory=dict)
    reason: str = Field(default="", max_length=1000)


class AssignmentRequest(BaseModel):
    decision_id: str = Field(min_length=1, max_length=64, alias="decisionId")
    assigned_user_id: str | None = Field(default=None, max_length=64, alias="assignedUserId")

    model_config = {"populate_by_name": True}


class VerdictRequest(BaseModel):
    verdict: str = Field(min_length=1, max_length=24)
    reason: str = Field(min_length=1, max_length=2000)
    expected_version: int = Field(ge=1, alias="expectedVersion")

    model_config = {"populate_by_name": True}


class WithdrawRequest(BaseModel):
    expected_version: int = Field(ge=1, alias="expectedVersion")
    reason: str = Field(default="", max_length=500)

    model_config = {"populate_by_name": True}


class ConflictHumanDecisionRequest(BaseModel):
    decision_id: str = Field(min_length=1, max_length=64, alias="decisionId")
    action: str = Field(min_length=1, max_length=24)
    new_decision: str = Field(default="", max_length=32, alias="newDecision")
    reason: str = Field(default="", max_length=2000)

    model_config = {"populate_by_name": True}


class DeliveryAuthorizationRequest(BaseModel):
    action: str = Field(min_length=1, max_length=16)
    reason: str = Field(min_length=1, max_length=2000)
    expected_fingerprint: str | None = Field(
        default=None, max_length=64, alias="expectedFingerprint"
    )
    waived_blockers: list[str] = Field(default_factory=list, alias="waivedBlockers")

    model_config = {"populate_by_name": True}


class DeliveryApplyPlanRequest(BaseModel):
    worktree_id: str = Field(min_length=1, max_length=64, alias="worktreeId")

    model_config = {"populate_by_name": True}


class DeliveryCommitBody(BaseModel):
    apply_id: str = Field(min_length=1, max_length=64, alias="applyId")
    message: str = Field(min_length=1, max_length=2000)

    model_config = {"populate_by_name": True}


class DeliveryCiBody(BaseModel):
    commit_id: str = Field(min_length=1, max_length=64, alias="commitId")

    model_config = {"populate_by_name": True}


class DeliveryMergeBody(BaseModel):
    commit_id: str = Field(min_length=1, max_length=64, alias="commitId")
    target_branch: str = Field(min_length=1, max_length=200, alias="targetBranch")
    message: str = Field(min_length=1, max_length=2000)

    model_config = {"populate_by_name": True}


def _stamp(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, str):
        return value
    return value.astimezone(UTC).isoformat().replace("+00:00", "Z")


def _session_row(row: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": str(row["id"]),
        "digestId": str(row["digest_id"]),
        "rootRunId": str(row["root_run_id"]) if row.get("root_run_id") else None,
        "teamId": str(row["team_id"]) if row.get("team_id") else None,
        "strategy": row.get("strategy") or "full",
        "status": row.get("status") or "pending",
        "totalFiles": int(row.get("total_files") or 0),
        "reviewedFiles": int(row.get("reviewed_files") or 0),
        "findingCount": int(row.get("finding_count") or 0),
        "costUsd": float(row.get("estimated_cost_usd") or 0),
        "createdAt": _stamp(row.get("created_at")),
        "completedAt": _stamp(row.get("completed_at")),
    }


def _load_session(db, tenant_id: str, session_id: str) -> dict[str, Any]:
    # id 是 UUID 列：非法字符串直接按「不存在」处理。否则 psycopg 会在绑定
    # 参数时抛 InvalidTextRepresentation，变成不带 CORS 头的 500；浏览器只能
    # 看到网络错误，SSE 客户端会误判为暂时故障而无限重连。
    try:
        uuid.UUID(session_id)
    except (AttributeError, TypeError, ValueError):
        raise HTTPException(404, "审查会话不存在")
    row = db.execute(
        "SELECT * FROM change_review_sessions WHERE tenant_id=? AND id=?",
        (tenant_id, session_id),
    ).fetchone()
    if not row:
        raise HTTPException(404, "审查会话不存在")
    return dict(row)


@router.post(
    "/api/change-reviews/sessions",
    responses={200: {"model": CreateSessionResponse}},
)
def create_session(
    body: SessionRequest,
    request: Request,
    auth=Depends(current_user),
    db=Depends(get_db),
):
    """创建审查会话。

    默认同步跑完整场审查（保持既有契约）；``deferExecution=true`` 时只冻结输入
    并登记 Agent，客户端拿到 session id 后可以立刻订阅 SSE，再用
    ``POST .../sessions/{sid}/start`` 启动执行。

    ``Idempotency-Key`` 由客户端为一次用户操作生成：重复点击或网络重试复用同一
    个会话，不会创建第二个审查任务。
    """
    digest = db.execute(
        "SELECT * FROM change_digests WHERE tenant_id=? AND id=?",
        (auth["tenant"], body.digest_id),
    ).fetchone()
    if not digest:
        raise HTTPException(404, "变更快照不存在")
    idempotency_key = (request.headers.get("Idempotency-Key") or "")[:128] or None
    if body.defer_execution:
        result = prepare_review(
            db,
            tenant_id=auth["tenant"],
            created_by=auth.get("sub") or None,
            digest_row=dict(digest),
            strategy=body.strategy,
            team_id=body.team_id,
            options=body.options,
            idempotency_key=idempotency_key,
        )
    else:
        result = run_review(
            db,
            tenant_id=auth["tenant"],
            created_by=auth.get("sub") or None,
            digest_row=dict(digest),
            strategy=body.strategy,
            team_id=body.team_id,
            options=body.options,
            client_factory=get_chat_client,
            idempotency_key=idempotency_key,
        )
    if not result.get("reused"):
        audit(
            db,
            auth,
            "change_review.session_created",
            "change_review_session",
            result["review_id"],
            {
                "digest_id": body.digest_id,
                "strategy": body.strategy,
                "status": result["status"],
                "deferred": body.defer_execution,
            },
        )
        db.commit()
    return result


def _run_session_in_background(tenant_id: str, session_id: str) -> None:
    """在独立连接上执行会话；失败时收敛状态，保证「重试」有明确起点。"""
    db = database.connect(tenant_id)
    try:
        execute_review(
            db,
            tenant_id=tenant_id,
            session_id=session_id,
            client_factory=get_chat_client,
            claimed=True,
        )
    except Exception as error:  # noqa: BLE001 - 后台执行必须留痕而不是静默悬挂
        try:
            db.rollback()
            mark_review_failed(
                db, tenant_id=tenant_id, session_id=session_id, error=str(error)
            )
        except Exception:  # pragma: no cover - 连接已失效时忽略
            pass
    finally:
        db.close()


@router.post(
    "/api/change-reviews/sessions/{session_id}/start",
    responses={200: {"model": StartSessionResponse}},
)
def start_session(
    session_id: str,
    auth=Depends(current_user),
    db=Depends(get_db),
):
    """启动一个已 prepared 的会话执行。

    幂等：``prepared -> running`` 的认领是原子条件更新，重复点击或并发启动只有
    一个生效，其余直接返回当前状态，不会产生第二个批次、也不会重复调用模型。
    执行在后台线程 + 独立连接上进行，客户端通过
    ``GET .../sessions/{sid}/events`` 观察进度。
    """
    _load_session(db, auth["tenant"], session_id)
    claimed = db.execute(
        "UPDATE change_review_sessions SET status='running' "
        "WHERE tenant_id=? AND id=? AND status='prepared' RETURNING id, root_run_id",
        (auth["tenant"], session_id),
    ).fetchone()
    if claimed is None:
        db.rollback()
        current = _load_session(db, auth["tenant"], session_id)
        return {
            "review_id": session_id,
            "root_run_id": str(current["root_run_id"]) if current.get("root_run_id") else "",
            "status": str(current.get("status") or ""),
            "started": False,
            "reused": True,
        }
    root_run_id = str(claimed["root_run_id"]) if claimed["root_run_id"] else ""
    audit(
        db,
        auth,
        "change_review.session_started",
        "change_review_session",
        session_id,
        {"status": "running"},
    )
    db.commit()
    worker = threading.Thread(
        target=_run_session_in_background,
        args=(auth["tenant"], session_id),
        name=f"change-review-{session_id[:8]}",
        daemon=True,
    )
    worker.start()
    return {
        "review_id": session_id,
        "root_run_id": root_run_id,
        "status": "running",
        "started": True,
        "reused": False,
    }


@router.post(
    "/api/change-reviews/sessions/{session_id}/decision-runs",
    responses={200: {"model": AnalysisBatchCreated}},
)
def create_session_decision_run(
    session_id: str,
    body: AnalysisBatchRequest,
    auth=Depends(current_user),
    db=Depends(get_db),
):
    """创建（或复用）一个 Analysis Batch：冻结 Reviewer 输入上下文。

    幂等键 = 冻结输入指纹 + 配置指纹；同一输入重复调用复用同一个 Decision Run。
    """
    _load_session(db, auth["tenant"], session_id)
    try:
        result = create_analysis_batch(
            db,
            tenant_id=auth["tenant"],
            session_id=session_id,
            model_profile_id=body.model_profile_id,
            reviewer_agent_version_id=body.reviewer_agent_version_id,
            budget_tokens=body.budget_tokens,
        )
    except AnalysisBatchError as error:
        db.rollback()
        raise HTTPException(400, str(error)) from None
    except ValueError as error:
        db.rollback()
        raise HTTPException(409, str(error)) from None
    if result["created"]:
        audit(
            db,
            auth,
            "change_review.analysis_batch_created",
            "change_review_decision_run",
            result["decisionRunId"],
            {
                "session_id": session_id,
                "findings": result["findings"],
                "conflicts": result["conflicts"],
                "omitted": result["omittedFindings"],
            },
        )
        db.commit()
    return result


@router.post(
    "/api/change-reviews/sessions/{session_id}/decision-runs/{decision_run_id}/execute",
    responses={200: {"model": AnalysisBatchExecuted}},
)
def execute_session_decision_run(
    session_id: str,
    decision_run_id: str,
    body: AnalysisBatchRequest,
    auth=Depends(current_user),
    db=Depends(get_db),
):
    """执行（或恢复）一个 Analysis Batch 的 Reviewer 调用。

    同键成功执行直接复用；RESPONDED 走恢复路径，不重复调模型、不重复计费。
    """
    _load_session(db, auth["tenant"], session_id)
    try:
        result = execute_analysis_batch(
            db,
            tenant_id=auth["tenant"],
            session_id=session_id,
            decision_run_id=decision_run_id,
            client_factory=get_chat_client,
            model_profile_id=body.model_profile_id,
        )
    except AnalysisBatchError as error:
        db.rollback()
        raise HTTPException(404, str(error)) from None
    except ReviewerError as error:
        # 快照缺失 / 同 Run 并发执行 / 同键不同输入都属于客户端可纠正的状态冲突。
        db.rollback()
        raise HTTPException(409, str(error)) from None
    audit(
        db,
        auth,
        "change_review.analysis_batch_executed",
        "change_review_decision_run",
        decision_run_id,
        {
            "session_id": session_id,
            "status": result.get("status"),
            "auto_validation": result.get("autoValidation"),
        },
    )
    db.commit()
    return result


@router.post(
    "/api/change-reviews/sessions/{session_id}/decision-runs/{decision_run_id}/conflict-resolutions",
    responses={200: {"model": ConflictResolutionRun}},
)
def resolve_session_decision_run_conflicts(
    session_id: str,
    decision_run_id: str,
    auth=Depends(current_user),
    db=Depends(get_db),
):
    """对一个 Analysis Batch 的全部冲突组执行确定性裁决（追加式、同输入幂等）。"""
    _load_session(db, auth["tenant"], session_id)
    try:
        result = resolve_batch_conflicts(
            db,
            tenant_id=auth["tenant"],
            session_id=session_id,
            decision_run_id=decision_run_id,
        )
    except AnalysisBatchError as error:
        db.rollback()
        raise HTTPException(400, str(error)) from None
    audit(
        db,
        auth,
        "change_review.conflicts_resolved",
        "change_review_decision_run",
        decision_run_id,
        {
            "session_id": session_id,
            "needs_human": result.get("needsHuman"),
            "auto_validation": result.get("autoValidation"),
        },
    )
    db.commit()
    return result



@router.get(
    "/api/change-reviews/sessions/{session_id}/conflict-resolutions",
    responses={200: {"model": ConflictHumanReviewQueue}},
)
def list_conflict_human_reviews(
    session_id: str,
    auth=Depends(current_user),
    db=Depends(get_db),
):
    """待人工处理的冲突裁决（确定性 Resolver 判定为 NEEDS_HUMAN 的记录）。"""
    _load_session(db, auth["tenant"], session_id)
    return {
        "sessionId": session_id,
        "items": conflict_human_review.human_review_queue(db, auth["tenant"], session_id),
    }


@router.get(
    "/api/change-reviews/sessions/{session_id}/conflict-resolutions/{resolution_id}/human-review",
    responses={200: {"model": ConflictHumanReviewPacket}},
)
def conflict_human_review_packet(
    session_id: str,
    resolution_id: str,
    auth=Depends(current_user),
    db=Depends(get_db),
):
    """冲突复核包：成员建议、冻结证据、关联 Decision 历史一次给全。"""
    _load_session(db, auth["tenant"], session_id)
    try:
        return conflict_human_review.human_review_packet(
            db, auth["tenant"], resolution_id, session_id=session_id
        )
    except conflict_human_review.HumanReviewError as error:
        raise HTTPException(404, str(error)) from None


@router.post(
    "/api/change-reviews/sessions/{session_id}/conflict-resolutions/{resolution_id}/human-decisions",
    responses={200: {"model": ConflictHumanDecisionResponse}},
)
def apply_conflict_human_decision(
    session_id: str,
    resolution_id: str,
    body: ConflictHumanDecisionRequest,
    request: Request,
    auth=Depends(current_user),
    db=Depends(get_db),
):
    """对 NEEDS_HUMAN 冲突裁决追加人工动作，并立即重新执行确定性验证。

    人工动作只追加 ``change_review_human_decisions``（带 resolution_id），
    不改写 Reviewer 的 PROPOSED 行；验证结果由 Validator 独立决定。
    """
    session = _load_session(db, auth["tenant"], session_id)
    try:
        result = conflict_human_review.apply_human_review(
            db,
            auth["tenant"],
            resolution_id,
            decision_id=body.decision_id,
            actor_user_id=auth["sub"],
            action=body.action,
            new_decision=body.new_decision,
            reason=body.reason,
            session_id=session_id,
        )
    except conflict_human_review.HumanReviewError as error:
        db.rollback()
        raise HTTPException(400, str(error)) from None
    db.commit()

    validation = auto_validate_decision_run(
        db,
        tenant_id=auth["tenant"],
        session_id=session_id,
        decision_run_id=result["decisionRunId"],
        root_run_id=str(session.get("root_run_id") or ""),
    )
    audit(
        db,
        auth,
        "change_review.conflict_human_decision",
        "change_review_conflict_resolution",
        resolution_id,
        {
            "session_id": session_id,
            "decision_id": body.decision_id,
            "action": body.action,
            "new_decision": body.new_decision,
            "validation_status": validation.get("status"),
            "request_id": request.headers.get("X-Request-Id"),
        },
    )
    db.commit()
    return {**result, "autoValidation": validation}


@router.get(
    "/api/change-reviews/sessions/{session_id}/delivery-gate",
    responses={200: {"model": DeliveryGateView}},
)
def session_delivery_gate(
    session_id: str,
    auth=Depends(current_user),
    db=Depends(get_db),
):
    """交付门禁：阻断项 + 当前授权 + 当前用户可执行动作。

    确定性评估，不调用模型；``fingerprint`` 会随任何审查状态变化而改变。
    """
    _load_session(db, auth["tenant"], session_id)
    return delivery_service.gate_view(
        db,
        tenant_id=auth["tenant"],
        session_id=session_id,
        user_id=auth["sub"],
    )


@router.get(
    "/api/change-reviews/sessions/{session_id}/delivery-gate/authorizations",
    responses={200: {"model": DeliveryAuthorizationHistory}},
)
def list_delivery_authorizations(
    session_id: str,
    auth=Depends(current_user),
    db=Depends(get_db),
):
    """交付授权历史（追加式）。最新一条即当前授权。"""
    _load_session(db, auth["tenant"], session_id)
    return delivery_service.authorization_history(
        db, tenant_id=auth["tenant"], session_id=session_id
    )


@router.post(
    "/api/change-reviews/sessions/{session_id}/delivery-gate/authorizations",
    responses={200: {"model": DeliveryAuthorizationResponse}},
)
def authorize_session_delivery(
    session_id: str,
    body: DeliveryAuthorizationRequest,
    request: Request,
    auth=Depends(current_user),
    db=Depends(get_db),
):
    """人工放行 / 豁免 / 拒绝交付。

    - APPROVE：门禁无阻断项时成立；
    - WAIVE：逐项列出可豁免的阻断项，并给出理由；
    - REJECT：随时可追加，撤销此前的放行意图。
    """
    _load_session(db, auth["tenant"], session_id)
    try:
        result = delivery_service.authorize(
            db,
            tenant_id=auth["tenant"],
            session_id=session_id,
            actor_user_id=auth["sub"],
            action=body.action,
            reason=body.reason,
            expected_fingerprint=body.expected_fingerprint,
            waived_blockers=body.waived_blockers,
            request_id=request.headers.get("X-Request-Id"),
        )
    except DeliveryError as error:
        db.rollback()
        detail: Any = str(error)
        if error.latest is not None:
            detail = {"message": str(error), "latest": error.latest}
        raise HTTPException(error.status_code, detail) from None
    if not result.get("reused"):
        record = result["authorization"]
        audit(
            db,
            auth,
            f"change_review.delivery_{record['action'].lower()}",
            "change_review_delivery_authorization",
            record["id"],
            {
                "session_id": session_id,
                "gate_fingerprint": record["gateFingerprint"],
                "waived_blockers": record["waivedBlockers"],
            },
        )
        db.commit()
    return result


@router.post(
    "/api/change-reviews/sessions/{session_id}/delivery-apply/plan",
    responses={200: {"model": DeliveryApplyPlan}},
)
def build_delivery_apply_plan(
    session_id: str,
    body: DeliveryApplyPlanRequest,
    auth=Depends(current_user),
    db=Depends(get_db),
):
    """生成只读 Apply 计划：设备只读探测 + 服务端模拟 hunk 匹配。

    不会写入任何文件；``planHash`` 是后续执行时的确认凭证。
    """
    try:
        return delivery_apply.build_plan(
            db,
            tenant_id=auth["tenant"],
            session_id=session_id,
            worktree_id=body.worktree_id,
            user_id=auth["sub"],
        )
    except delivery_apply_exceptions.ApplyTargetInvalid as error:
        db.rollback()
        raise HTTPException(error.status_code, str(error)) from None
    except DeliveryError as error:
        db.rollback()
        raise HTTPException(error.status_code, str(error)) from None


@router.get(
    "/api/change-reviews/sessions/{session_id}/delivery-apply",
    responses={200: {"model": DeliveryApplyHistory}},
)
def list_delivery_apply(
    session_id: str,
    auth=Depends(current_user),
    db=Depends(get_db),
):
    """Apply 历史（追加式）。"""
    try:
        return delivery_apply.history(
            db, tenant_id=auth["tenant"], session_id=session_id
        )
    except DeliveryError as error:
        db.rollback()
        raise HTTPException(error.status_code, str(error)) from None


@router.post(
    "/api/change-reviews/sessions/{session_id}/delivery-apply",
    responses={200: {"model": DeliveryApplyResponse}},
)
def execute_delivery_apply(
    session_id: str,
    body: DeliveryApplyRequest,
    request: Request,
    auth=Depends(current_user),
    db=Depends(get_db),
):
    """受控 Apply：校验授权 → 重新评估门禁 → 比对计划 → 设备逐文件写入。

    失败时返回 409，并在 ``detail`` 里携带最新 Apply 记录，便于重试。
    不执行 git commit / CI。
    """
    try:
        result = delivery_apply.execute(
            db,
            tenant_id=auth["tenant"],
            session_id=session_id,
            actor_user_id=auth["sub"],
            authorization_id=body.authorizationId,
            worktree_id=body.worktreeId,
            plan_hash=body.planHash,
            request_id=request.headers.get("X-Request-Id"),
        )
    except delivery_apply_exceptions.ApplyFailed as error:
        db.rollback()
        detail: Any = str(error)
        if error.latest is not None:
            detail = {"message": str(error), "latest": error.latest}
        raise HTTPException(error.status_code, detail) from None
    except DeliveryError as error:
        db.rollback()
        detail = str(error)
        if error.latest is not None:
            detail = {"message": str(error), "latest": error.latest}
        raise HTTPException(error.status_code, detail) from None
    apply_row = result["apply"]
    if not result.get("reused"):
        audit(
            db,
            auth,
            "change_review.delivery_apply_executed",
            "change_review_delivery_apply",
            apply_row["id"],
            {
                "session_id": session_id,
                "authorization_id": apply_row["authorizationId"],
                "worktree_id": apply_row["worktreeId"],
                "plan_hash": apply_row["planHash"],
                "status": apply_row["status"],
                "applied_count": apply_row["appliedCount"],
                "already_applied_count": apply_row["alreadyAppliedCount"],
                "failed_count": apply_row["failedCount"],
            },
        )
        db.commit()
    return result


@router.post(
    "/api/change-reviews/sessions/{session_id}/delivery-commit",
    responses={200: {"model": DeliveryCommitResponse}},
)
def execute_delivery_commit(
    session_id: str,
    body: DeliveryCommitBody,
    request: Request,
    auth=Depends(current_user),
    db=Depends(get_db),
):
    """受控 Commit：把一条已成功的 Apply 提交为 Worktree commit。

    设备端逐路径过 files_scope 并校验 expected_head；提交成功后回写
    worktree base_commit。不 push 远端。
    """
    try:
        result = delivery_commit.execute_commit(
            db,
            tenant_id=auth["tenant"],
            session_id=session_id,
            actor_user_id=auth["sub"],
            apply_id=body.apply_id,
            message=body.message,
            request_id=request.headers.get("X-Request-Id"),
        )
    except DeliveryError as error:
        db.rollback()
        detail: Any = str(error)
        if error.latest is not None:
            detail = {"message": str(error), "latest": error.latest}
        raise HTTPException(error.status_code, detail) from None
    if not result.get("reused"):
        record = result["commit"]
        audit(
            db,
            auth,
            "change_review.delivery_commit",
            "change_review_delivery_commit",
            record["id"],
            {
                "session_id": session_id,
                "apply_id": record["applyId"],
                "worktree_id": record["worktreeId"],
                "commit_hash": record["commitHash"],
                "branch": record["branch"],
                "file_count": record["fileCount"],
            },
        )
        db.commit()
    return result


@router.post(
    "/api/change-reviews/sessions/{session_id}/delivery-ci",
    responses={200: {"model": DeliveryCiResponse}},
)
def run_delivery_ci(
    session_id: str,
    body: DeliveryCiBody,
    request: Request,
    auth=Depends(current_user),
    db=Depends(get_db),
):
    """本地受控校验门禁：逐文件比对 HEAD 内容 SHA-256 与 Apply 计划。

    结果写入追加式 CI 记录；merge 必须引用 result='verified' 的记录。
    """
    try:
        result = delivery_commit.run_ci(
            db,
            tenant_id=auth["tenant"],
            session_id=session_id,
            actor_user_id=auth["sub"],
            commit_id=body.commit_id,
            request_id=request.headers.get("X-Request-Id"),
            idempotency_key=request.headers.get("Idempotency-Key"),
        )
    except DeliveryError as error:
        db.rollback()
        detail = str(error)
        if error.latest is not None:
            detail = {"message": str(error), "latest": error.latest}
        raise HTTPException(error.status_code, detail) from None
    if not result.get("reused"):
        record = result["ci"]
        audit(
            db,
            auth,
            "change_review.delivery_ci",
            "change_review_delivery_ci_run",
            record["id"],
            {
                "session_id": session_id,
                "commit_id": record["commitId"],
                "result": record["result"],
                "checks": len(record["checks"]),
            },
        )
        db.commit()
    return result


@router.post(
    "/api/change-reviews/sessions/{session_id}/delivery-merge",
    responses={200: {"model": DeliveryMergeResponse}},
)
def execute_delivery_merge(
    session_id: str,
    body: DeliveryMergeBody,
    request: Request,
    auth=Depends(current_user),
    db=Depends(get_db),
):
    """受控 Merge：目标分支由请求显式指定，设备端复核后 --no-ff 合并。

    前置条件：commit 已提交且 CI 校验 verified；冲突时设备端自动 abort，
    服务端以 409 留痕。不 push 远端。
    """
    try:
        result = delivery_commit.execute_merge(
            db,
            tenant_id=auth["tenant"],
            session_id=session_id,
            actor_user_id=auth["sub"],
            commit_id=body.commit_id,
            target_branch=body.target_branch,
            message=body.message,
            request_id=request.headers.get("X-Request-Id"),
        )
    except DeliveryError as error:
        db.rollback()
        detail = str(error)
        if error.latest is not None:
            detail = {"message": str(error), "latest": error.latest}
        raise HTTPException(error.status_code, detail) from None
    if not result.get("reused"):
        record = result["merge"]
        audit(
            db,
            auth,
            "change_review.delivery_merge",
            "change_review_delivery_merge",
            record["id"],
            {
                "session_id": session_id,
                "commit_id": record["commitId"],
                "target_branch": record["targetBranch"],
                "head_after": record["headAfter"],
            },
        )
        db.commit()
    return result


@router.get(
    "/api/change-reviews/sessions/{session_id}/delivery-commits",
    responses={200: {"model": DeliveryCommitHistory}},
)
def list_delivery_commits(
    session_id: str,
    auth=Depends(current_user),
    db=Depends(get_db),
):
    """Commit / CI / Merge 历史（追加式）。"""
    try:
        return delivery_commit.history(db, tenant_id=auth["tenant"], session_id=session_id)
    except DeliveryError as error:
        db.rollback()
        raise HTTPException(error.status_code, str(error)) from None


@router.get(
    "/api/change-reviews/sessions/{session_id}/delivery-audit",
    responses={200: {"model": DeliveryAudit}},
)
def get_delivery_audit(
    session_id: str,
    auth=Depends(current_user),
    db=Depends(get_db),
):
    """交付审计：完整时间线 + 一致性校验 + 可恢复动作。"""
    try:
        return delivery_recovery.audit(
            db, tenant_id=auth["tenant"], session_id=session_id
        )
    except DeliveryError as error:
        db.rollback()
        raise HTTPException(error.status_code, str(error)) from None


@router.get(
    "/api/change-reviews/sessions/{session_id}/delivery-recovery-plan",
    responses={200: {"model": DeliveryRecoveryPlan}},
)
def get_delivery_recovery_plan(
    session_id: str,
    auth=Depends(current_user),
    db=Depends(get_db),
):
    """只读恢复建议：可撤销的 Apply、可重跑的 CI、可重试的 Merge 与清理。"""
    try:
        return delivery_recovery.recovery_plan(
            db, tenant_id=auth["tenant"], session_id=session_id
        )
    except DeliveryError as error:
        db.rollback()
        raise HTTPException(error.status_code, str(error)) from None


@router.post(
    "/api/change-reviews/sessions/{session_id}/delivery-recover",
    responses={200: {"model": DeliveryRecoveryResponse}},
)
def execute_delivery_recovery(
    session_id: str,
    body: DeliveryRecoveryRequest,
    request: Request,
    auth=Depends(current_user),
    db=Depends(get_db),
):
    """统一恢复入口：回滚未提交的 Apply、还原单文件、或重跑 CI。"""
    action = (body.action or "").strip().upper()
    if action not in ("ROLLBACK_APPLY", "RESTORE_FILE", "RETRY_CI"):
        raise HTTPException(422, "action 必须是 ROLLBACK_APPLY / RESTORE_FILE / RETRY_CI")
    if action in ("ROLLBACK_APPLY", "RESTORE_FILE") and not (body.applyId or "").strip():
        raise HTTPException(422, "该动作需要 applyId")
    if action == "RESTORE_FILE" and not (body.path or "").strip():
        raise HTTPException(422, "RESTORE_FILE 需要 path")
    if action == "RETRY_CI" and not (body.commitId or "").strip():
        raise HTTPException(422, "RETRY_CI 需要 commitId")
    request_id = request.headers.get("X-Request-Id")
    try:
        if action == "RETRY_CI":
            result = delivery_recovery.retry_ci(
                db,
                tenant_id=auth["tenant"],
                session_id=session_id,
                actor_user_id=auth["sub"],
                commit_id=body.commitId,
                request_id=request_id,
            )
            payload = {
                "action": action,
                "recovery": None,
                "ci": result["ci"],
                "reused": result["reused"],
            }
            resource_id = result["ci"]["id"]
            resource_type = "change_review_delivery_ci_run"
        else:
            if action == "ROLLBACK_APPLY":
                result = delivery_recovery.rollback_apply(
                    db,
                    tenant_id=auth["tenant"],
                    session_id=session_id,
                    actor_user_id=auth["sub"],
                    apply_id=body.applyId,
                    request_id=request_id,
                )
            else:
                result = delivery_recovery.restore_file(
                    db,
                    tenant_id=auth["tenant"],
                    session_id=session_id,
                    actor_user_id=auth["sub"],
                    apply_id=body.applyId,
                    path=body.path,
                    request_id=request_id,
                )
            payload = {
                "action": action,
                "recovery": result["recovery"],
                "ci": None,
                "reused": result["reused"],
            }
            resource_id = result["recovery"]["id"]
            resource_type = "change_review_delivery_recovery"
    except DeliveryError as error:
        db.rollback()
        detail = str(error)
        if error.latest is not None:
            detail = {"message": str(error), "latest": error.latest}
        raise HTTPException(error.status_code, detail) from None
    if not payload["reused"]:
        audit(
            db,
            auth,
            f"change_review.delivery_{action.lower()}",
            resource_type,
            resource_id,
            {
                "session_id": session_id,
                "apply_id": body.applyId,
                "commit_id": body.commitId,
                "path": body.path,
            },
        )
        db.commit()
    return payload


@router.post(
    "/api/change-reviews/sessions/{session_id}/delivery-cleanup",
    responses={200: {"model": DeliveryCleanupResponse}},
)
def execute_delivery_cleanup(
    session_id: str,
    body: DeliveryCleanupRequest,
    request: Request,
    auth=Depends(current_user),
    db=Depends(get_db),
):
    """移除 Worktree 目录并尝试安全删除分支；分支未合并时保留并记为 partial。"""
    try:
        result = delivery_recovery.cleanup_worktree(
            db,
            tenant_id=auth["tenant"],
            session_id=session_id,
            actor_user_id=auth["sub"],
            worktree_id=body.worktreeId,
            request_id=request.headers.get("X-Request-Id"),
        )
    except DeliveryError as error:
        db.rollback()
        detail = str(error)
        if error.latest is not None:
            detail = {"message": str(error), "latest": error.latest}
        raise HTTPException(error.status_code, detail) from None
    if not result.get("reused"):
        record = result["cleanup"]
        audit(
            db,
            auth,
            "change_review.delivery_cleanup",
            "change_review_delivery_cleanup",
            record["id"],
            {
                "session_id": session_id,
                "worktree_id": record["worktreeId"],
                "branch": record["branch"],
                "path_removed": record["pathRemoved"],
                "branch_removed": record["branchRemoved"],
                "status": record["status"],
            },
        )
        db.commit()
    return result


@router.get(
    "/api/change-reviews/sessions",
    responses={200: {"model": list[SessionRecord]}},
)
def list_sessions(auth=Depends(current_user), db=Depends(get_db)):
    rows = db.execute(
        "SELECT * FROM change_review_sessions WHERE tenant_id=? ORDER BY created_at DESC LIMIT 30",
        (auth["tenant"],),
    ).fetchall()
    return [_session_row(dict(row)) for row in rows]


@router.get(
    "/api/change-reviews/sessions/{session_id}",
    responses={200: {"model": SessionRecord}},
)
def get_session(session_id: str, auth=Depends(current_user), db=Depends(get_db)):
    return _session_row(_load_session(db, auth["tenant"], session_id))


@router.get(
    "/api/change-reviews/sessions/{session_id}/agents",
    responses={200: {"model": list[AgentRecord]}},
)
def session_agents(session_id: str, auth=Depends(current_user), db=Depends(get_db)):
    _load_session(db, auth["tenant"], session_id)
    rows = db.execute(
        "SELECT id,role,status,findings_count,prompt_tokens,completion_tokens,latency_ms,"
        "cost_usd,error,skip_reason,agent_version_id,harness_id,run_id,completed_at "
        "FROM change_review_agents WHERE tenant_id=? AND session_id=? ORDER BY role",
        (auth["tenant"], session_id),
    ).fetchall()
    return [
        {
            **{key: row[key] for key in row.keys() if key not in {"cost_usd", "id"}},
            "id": str(row["id"]),
            "runId": str(row["run_id"]) if row["run_id"] else None,
            "costUsd": float(row["cost_usd"] or 0),
            "completedAt": _stamp(row["completed_at"]),
        }
        for row in rows
    ]


@router.get(
    "/api/change-reviews/sessions/{session_id}/findings",
    responses={200: {"model": list[FindingRecord]}},
)
def session_findings(session_id: str, auth=Depends(current_user), db=Depends(get_db)):
    _load_session(db, auth["tenant"], session_id)
    rows = db.execute(
        "SELECT f.*, a.role AS agent_role FROM change_review_findings f "
        "LEFT JOIN change_review_agents a ON a.id=f.source_agent_id "
        "WHERE f.tenant_id=? AND f.session_id=? ORDER BY f.created_at",
        (auth["tenant"], session_id),
    ).fetchall()
    return [
        {
            "id": str(row["id"]),
            "canonicalFindingId": str(row["canonical_finding_id"]) if row["canonical_finding_id"] else None,
            "sourceAgentId": str(row["source_agent_id"]) if row["source_agent_id"] else None,
            "sourceAgentRole": row["agent_role"],
            "category": row["category"],
            "severity": row["severity"],
            "title": row["title"],
            "description": row["description"],
            "filePath": row["file_path"],
            "startLine": row["start_line"],
            "endLine": row["end_line"],
            "quote": row["quote"],
            "confidence": float(row["confidence"] or 0),
            "verificationStatus": row["verification_status"],
            "reasoning": row["reasoning"],
            "recommendation": row["recommendation"],
            "status": row["status"],
            "version": int(row["version"] or 1),
            "reviewerDecision": row["reviewer_decision"] or "",
            "evidence": json.loads(row["evidence"]) if isinstance(row["evidence"], str) else (row["evidence"] or {}),
            "rawPayload": json.loads(row["raw_payload"]) if isinstance(row["raw_payload"], str) else (row["raw_payload"] or {}),
            "createdAt": _stamp(row["created_at"]),
            "updatedAt": _stamp(row["updated_at"]),
        }
        for row in rows
    ]


def _load_finding(db, tenant_id: str, session_id: str, finding_id: str):
    _load_session(db, tenant_id, session_id)
    row = db.execute(
        "SELECT id FROM change_review_findings "
        "WHERE tenant_id=? AND session_id=? AND id=?",
        (tenant_id, session_id, finding_id),
    ).fetchone()
    if not row:
        raise HTTPException(404, "Finding 不存在")
    return finding_id


def _load_decision(db, tenant_id: str, session_id: str, decision_id: str):
    """Load a decision through its tenant and session parents; hide foreign IDs."""
    _load_session(db, tenant_id, session_id)
    row = db.execute(
        "SELECT d.* FROM change_review_decisions d "
        "JOIN change_review_decision_runs r "
        " ON r.tenant_id=d.tenant_id AND r.id=d.decision_run_id "
        "WHERE d.tenant_id=? AND d.session_id=? AND d.id=? AND r.session_id=?",
        (tenant_id, session_id, decision_id, session_id),
    ).fetchone()
    if not row:
        raise HTTPException(404, "Decision 不存在")
    return dict(row)


def _decision_record(row) -> dict[str, Any]:
    return {
        "id": str(row["id"]),
        "decisionRunId": str(row["decision_run_id"]),
        "findingId": str(row["finding_id"]),
        "verdict": row["decision"],
        "severity": row["severity"],
        "confidence": float(row["confidence"]) if row["confidence"] is not None else None,
        "stage": row["stage"],
        "reviewerExecutionId": str(row["reviewer_execution_id"])
        if row["reviewer_execution_id"] else None,
        "canonicalFindingId": str(row["canonical_finding_id"])
        if row["canonical_finding_id"] else None,
        "reasoningSummary": row["reasoning_summary"] or "",
        "sequence": int(row["sequence"] or 0),
        "createdAt": _stamp(row["created_at"]),
    }


def _decision_run_row(row) -> dict[str, Any]:
    return {
        "id": str(row["id"]),
        "sessionId": str(row["session_id"]),
        "status": row["status"],
        "totalFindings": int(row["total_findings"] or 0),
        "confirmedCount": int(row["confirmed_count"] or 0),
        "rejectedCount": int(row["rejected_count"] or 0),
        "needsHumanCount": int(row["needs_human_count"] or 0),
        "decisionCount": int(row.get("decision_count") or 0),
        "startedAt": _stamp(row["started_at"]),
        "completedAt": _stamp(row["completed_at"]),
        "createdAt": _stamp(row["created_at"]),
    }


@router.get(
    "/api/change-reviews/sessions/{session_id}/decision-runs",
    responses={200: {"model": list[DecisionRunRecord]}},
)
def session_decision_runs(
    session_id: str,
    auth=Depends(current_user),
    db=Depends(get_db),
):
    """列出会话内全部 Decision Run（只读），按创建时间倒序。

    UI 需要先选 Run 再列 Decision；没有这个端点时只能让用户手输 Run ID。
    """
    _load_session(db, auth["tenant"], session_id)
    rows = db.execute(
        "SELECT r.*, ("
        "  SELECT COUNT(*) FROM change_review_decisions d "
        "  WHERE d.tenant_id=r.tenant_id AND d.decision_run_id=r.id"
        ") AS decision_count "
        "FROM change_review_decision_runs r "
        "WHERE r.tenant_id=? AND r.session_id=? "
        "ORDER BY r.created_at DESC, r.id",
        (auth["tenant"], session_id),
    ).fetchall()
    return [_decision_run_row(row) for row in rows]


@router.get(
    "/api/change-reviews/sessions/{session_id}/decision-runs/{decision_run_id}/decisions",
    responses={200: {"model": list[DecisionRecord]}},
)
def decision_run_decisions(
    session_id: str,
    decision_run_id: str,
    auth=Depends(current_user),
    db=Depends(get_db),
):
    """List immutable PROPOSED and VALIDATED rows in their stable sequence order."""
    _load_session(db, auth["tenant"], session_id)
    run = db.execute(
        "SELECT id FROM change_review_decision_runs "
        "WHERE tenant_id=? AND session_id=? AND id=?",
        (auth["tenant"], session_id, decision_run_id),
    ).fetchone()
    if not run:
        raise HTTPException(404, "Decision Run 不存在")
    rows = db.execute(
        "SELECT * FROM change_review_decisions "
        "WHERE tenant_id=? AND session_id=? AND decision_run_id=? ORDER BY sequence",
        (auth["tenant"], session_id, decision_run_id),
    ).fetchall()
    return [_decision_record(row) for row in rows]


@router.get(
    "/api/change-reviews/sessions/{session_id}/decisions/{decision_id}",
    responses={200: {"model": DecisionDetailResponse}},
)
def decision_detail(
    session_id: str,
    decision_id: str,
    auth=Depends(current_user),
    db=Depends(get_db),
):
    """Read a decision and its separate evidence, execution, resolution and validation history."""
    from services.change_review.conflict_resolution.persistence import load_resolutions
    from services.change_review.validator.persistence import load_validation_history

    row = _load_decision(db, auth["tenant"], session_id, decision_id)
    finding_row = db.execute(
        "SELECT id,category,severity,title,description,file_path,start_line,end_line,quote,"
        "verification_status FROM change_review_findings "
        "WHERE tenant_id=? AND session_id=? AND id=?",
        (auth["tenant"], session_id, row["finding_id"]),
    ).fetchone()
    if not finding_row:
        raise HTTPException(404, "Finding 不存在")
    evidence_rows = db.execute(
        "SELECT id,file_path,start_line,end_line,quote,evidence_type,validation_status,excerpt_hash "
        "FROM change_review_decision_evidence WHERE tenant_id=? AND decision_id=? "
        "ORDER BY created_at,id",
        (auth["tenant"], decision_id),
    ).fetchall()
    reviewer = None
    execution_id = row.get("reviewer_execution_id")
    if execution_id:
        execution = db.execute(
            "SELECT id,status,provider,model,prompt_version,context_fingerprint,"
            "prompt_tokens,completion_tokens,latency_ms,cost_usd,error,created_at "
            "FROM change_review_reviewer_executions "
            "WHERE tenant_id=? AND session_id=? AND decision_run_id=? AND id=?",
            (auth["tenant"], session_id, row["decision_run_id"], execution_id),
        ).fetchone()
        if execution:
            reviewer = {
                "id": str(execution["id"]), "status": execution["status"],
                "provider": execution["provider"], "model": execution["model"],
                "promptVersion": execution["prompt_version"],
                "contextFingerprint": execution["context_fingerprint"],
                "promptTokens": int(execution["prompt_tokens"] or 0),
                "completionTokens": int(execution["completion_tokens"] or 0),
                "latencyMs": int(execution["latency_ms"] or 0),
                "costUsd": float(execution["cost_usd"] or 0),
                "error": execution["error"] or "",
                "createdAt": _stamp(execution["created_at"]),
            }
    resolutions = load_resolutions(db, auth["tenant"], str(row["decision_run_id"]))
    finding_id = str(row["finding_id"])
    related_resolutions = [
        item for item in resolutions
        if any(member.get("findingId") == finding_id for member in item.get("members", []))
    ]
    humans = db.execute(
        "SELECT id,sequence,actor_user_id,action,previous_decision,new_decision,reason,"
        "verdict,assignment_id,resolution_id,created_at "
        "FROM change_review_human_decisions WHERE tenant_id=? AND decision_id=? ORDER BY sequence",
        (auth["tenant"], decision_id),
    ).fetchall()
    validation_history = load_validation_history(db, auth["tenant"], decision_id)
    # VALIDATED 是验证通过后「追加」的新决策行，验证运行记录挂在被验证的源
    # PROPOSED 行上。前端要展示「Validator 为什么接受」，就必须能回到源行，
    # 所以这里显式给出 sourceDecisionId，而不是让 UI 靠 findingId 猜。
    source_decision_id = None
    root_cause = row.get("root_cause") or ""
    if isinstance(root_cause, str) and root_cause.startswith("validated:"):
        source_run_id = root_cause.split(":", 1)[1].strip()
        if source_run_id:
            source_row = db.execute(
                "SELECT decision_id FROM change_review_validation_runs "
                "WHERE tenant_id=? AND id=?",
                (auth["tenant"], source_run_id),
            ).fetchone()
            if source_row:
                source_decision_id = str(source_row["decision_id"])
    history = [{
        "kind": "DECISION", "sourceId": str(row["id"]), "sequence": int(row["sequence"] or 0),
        "createdBy": None, "createdAt": _stamp(row["created_at"]), "stage": row["stage"],
    }]
    history.extend({
        "kind": "HUMAN_DECISION", "sourceId": str(item["id"]),
        "sequence": int(item["sequence"] or 0), "createdBy": str(item["actor_user_id"]),
        "createdAt": _stamp(item["created_at"]),
    } for item in humans)
    history.extend({
        "kind": "VALIDATION", "sourceId": item["id"], "sequence": index,
        "createdBy": None, "createdAt": item["createdAt"], "status": item["status"],
    } for index, item in enumerate(validation_history, start=1))
    history.sort(key=lambda item: (item["createdAt"], item["kind"], item["sequence"]))
    return {
        "decision": _decision_record(row),
        "finding": {
            "id": str(finding_row["id"]), "category": finding_row["category"],
            "severity": finding_row["severity"], "title": finding_row["title"],
            "description": finding_row["description"], "filePath": finding_row["file_path"],
            "startLine": finding_row["start_line"], "endLine": finding_row["end_line"],
            "quote": finding_row["quote"], "verificationStatus": finding_row["verification_status"],
        },
        "evidence": [{
            "id": str(item["id"]), "filePath": item["file_path"],
            "startLine": item["start_line"], "endLine": item["end_line"],
            "quote": item["quote"], "type": item["evidence_type"],
            "validationStatus": item["validation_status"],
            # excerpt_hash 是 CHAR(64)：未写入时返回 64 个空格，直接下发会让 UI
            # 显示出无意义的空白。空值一律折叠成 null。
            "excerptHash": (item["excerpt_hash"] or "").strip() or None,
        } for item in evidence_rows],
        "reviewerExecution": reviewer,
        "conflictResolutions": related_resolutions,
        "humanDecisions": [{
            "id": str(item["id"]), "sequence": int(item["sequence"] or 0),
            "actorUserId": str(item["actor_user_id"]), "action": item["action"],
            "previousDecision": item["previous_decision"], "newDecision": item["new_decision"],
            "reason": item["reason"], "verdict": item["verdict"],
            "assignmentId": str(item["assignment_id"]) if item["assignment_id"] else None,
            "resolutionId": str(item["resolution_id"]) if item["resolution_id"] else None,
            "createdAt": _stamp(item["created_at"]),
        } for item in humans],
        "validationHistory": validation_history,
        "sourceDecisionId": source_decision_id,
        "history": history,
    }


def _validation_failure(error: Exception) -> None:
    """把 Validator 领域异常映射成稳定 HTTP 语义。

    资源不存在与跨会话/跨租户引用一律 404（沿用本路由隐藏外部 ID 的策略），
    幂等键指纹冲突与状态机违规属于客户端可纠正的 409。
    """
    from services.change_review.validator.exceptions import (
        AuthorityError,
        IdempotencyConflict,
        ValidationStateError,
        ValidatorInputError,
    )

    if isinstance(error, ValidatorInputError):
        raise HTTPException(404, str(error)) from None
    if isinstance(error, AuthorityError):
        raise HTTPException(403, str(error)) from None
    if isinstance(error, (IdempotencyConflict, ValidationStateError)):
        raise HTTPException(409, str(error)) from None
    raise


def _validated_decision_id(db, tenant_id: str, validation_run_id: str | None) -> str | None:
    """按验证运行回查它追加的 VALIDATED 决策行。

    幂等复用（``reused=True``）时领域层直接短路，不重算也不回传产物 ID；
    但客户端重放必须拿到同一个权威结果，否则无法定位已成立的 VALIDATED 行。
    Validator 追加行时把 ``root_cause`` 写成 ``validated:<run_id>``，这里据此回查，
    不新增任何写入路径。
    """
    if not validation_run_id:
        return None
    row = db.execute(
        "SELECT id FROM change_review_decisions "
        "WHERE tenant_id=? AND stage='VALIDATED' AND root_cause=?",
        (tenant_id, f"validated:{validation_run_id}"),
    ).fetchone()
    return str(row["id"]) if row else None


@router.post(
    "/api/change-reviews/sessions/{session_id}/decisions/{decision_id}/validations",
    responses={200: {"model": ValidateDecisionResponse}},
)
def validate_decision(
    session_id: str,
    decision_id: str,
    auth=Depends(current_user),
    db=Depends(get_db),
):
    """对一条 PROPOSED 裁决执行确定性验证。

    本处理器不写 ``stage``：VALIDATED 只能由 Validator 的正式事务追加
    （``validator.persistence.append_validated_decision``），因此这里只调用
    领域入口并回传权威结果。幂等由 Validator 的 request_hash 承担
    （tenant+session+decision+input_fingerprint+validator_version），不再叠加
    一套互相冲突的 HTTP 幂等层。
    """
    from services.change_review.validator.service import run_decision_validation

    _load_decision(db, auth["tenant"], session_id, decision_id)
    try:
        result = run_decision_validation(db, auth["tenant"], session_id, decision_id)
    except Exception as error:  # noqa: BLE001 - 统一映射领域异常
        db.rollback()
        _validation_failure(error)
        raise
    audit(
        db,
        auth,
        "change_review.decision_validated",
        "change_review_decision",
        decision_id,
        {
            "session_id": session_id,
            "validation_run_id": result.get("validationRunId"),
            "status": result.get("status"),
            "result": result.get("result"),
            "reused": bool(result.get("reused")),
        },
    )
    db.commit()
    return {
        "decisionId": decision_id,
        "validationRunId": result.get("validationRunId"),
        "status": result.get("status"),
        "result": result.get("result"),
        "reused": bool(result.get("reused")),
        "validatedDecisionId": result.get("validatedDecisionId")
        or _validated_decision_id(db, auth["tenant"], result.get("validationRunId")),
        "checks": result.get("checks") or [],
        "error": result.get("error") or "",
    }


@router.post(
    "/api/change-reviews/sessions/{session_id}/decision-runs/{decision_run_id}/validations",
    responses={200: {"model": ValidateDecisionRunResponse}},
)
def validate_decision_run(
    session_id: str,
    decision_run_id: str,
    request: Request,
    auth=Depends(current_user),
    db=Depends(get_db),
):
    """批量验证一个 Decision Run 内全部 PROPOSED 裁决（按 sequence 顺序）。

    单条失败不阻塞其余，各自独立运行；计数与逐条结果一并返回。
    """
    from services.change_review.validator.service import run_session_validations

    _load_session(db, auth["tenant"], session_id)
    run = db.execute(
        "SELECT id FROM change_review_decision_runs "
        "WHERE tenant_id=? AND session_id=? AND id=?",
        (auth["tenant"], session_id, decision_run_id),
    ).fetchone()
    if not run:
        raise HTTPException(404, "Decision Run 不存在")
    try:
        limit = int(request.query_params.get("limit") or 500)
    except ValueError:
        limit = 500
    limit = max(1, min(5000, limit))
    try:
        result = run_session_validations(
            db, auth["tenant"], session_id, decision_run_id=decision_run_id, limit=limit
        )
    except Exception as error:  # noqa: BLE001 - 统一映射领域异常
        db.rollback()
        _validation_failure(error)
        raise
    audit(
        db,
        auth,
        "change_review.decision_run_validated",
        "change_review_decision_run",
        decision_run_id,
        {"session_id": session_id, "counts": result.get("counts"), "total": result.get("total")},
    )
    db.commit()
    return {
        "sessionId": session_id,
        "decisionRunId": decision_run_id,
        "counts": result.get("counts") or {},
        "total": int(result.get("total") or 0),
        "results": result.get("results") or [],
    }


@router.get(
    "/api/change-reviews/sessions/{session_id}/decisions/{decision_id}/validations",
    responses={200: {"model": DecisionValidationHistoryResponse}},
)
def decision_validation_history(
    session_id: str,
    decision_id: str,
    auth=Depends(current_user),
    db=Depends(get_db),
):
    """某条裁决的验证历史（追加式，含 FAILED 重试与逐项检查）。"""
    from services.change_review.validator.persistence import load_validation_history

    _load_decision(db, auth["tenant"], session_id, decision_id)
    return {
        "decisionId": decision_id,
        "items": load_validation_history(db, auth["tenant"], decision_id),
    }


@router.get(
    "/api/change-reviews/sessions/{session_id}/findings/{finding_id}/versions",
    responses={200: {"model": list[FindingSnapshotRecord]}},
)
def finding_versions(
    session_id: str,
    finding_id: str,
    auth=Depends(current_user),
    db=Depends(get_db),
):
    """版本 1 是不可覆盖的原始 Agent 输出；后续每次修改追加一个版本。"""
    _load_finding(db, auth["tenant"], session_id, finding_id)
    return list_versions(db, auth["tenant"], finding_id)


@router.patch(
    "/api/change-reviews/sessions/{session_id}/findings/{finding_id}",
    responses={200: {"model": AmendFindingResponse}},
)
def amend_finding(
    session_id: str,
    finding_id: str,
    body: FindingAmendRequest,
    auth=Depends(current_user),
    db=Depends(get_db),
):
    """带乐观锁的 Finding 修正；不覆盖历史版本。"""
    _load_finding(db, auth["tenant"], session_id, finding_id)
    try:
        snapshot = append_version(
            db,
            auth["tenant"],
            finding_id,
            changes=body.changes,
            expected_version=body.expected_version,
            created_by=auth.get("sub") or None,
            reason=body.reason,
        )
    except VersionConflictError as error:
        db.rollback()
        raise HTTPException(409, str(error)) from None
    except (KeyError, ValueError) as error:
        db.rollback()
        raise HTTPException(400, str(error)) from None
    audit(
        db, auth, "change_review.finding_amended", "change_review_finding", finding_id,
        {"session_id": session_id, "version": snapshot["version"], "reason": body.reason},
    )
    db.commit()
    return {"findingId": finding_id, "version": snapshot["version"], "snapshot": snapshot}


@router.get(
    "/api/change-reviews/sessions/{session_id}/conflicts",
    responses={200: {"model": list[ConflictGroupRecord]}},
)
def session_conflicts(
    session_id: str,
    request: Request,
    auth=Depends(current_user),
    db=Depends(get_db),
):
    """会话内冲突分组，按 (conflict_type, created_at) 升序。

    返回数组以保持既有契约；`status` / `limit` / `offset` 为可选查询参数。
    """
    _load_session(db, auth["tenant"], session_id)
    items = load_conflict_groups(db, auth["tenant"], session_id)
    status = (request.query_params.get("status") or "").strip()
    if status:
        items = [item for item in items if item.get("status") == status]
    try:
        offset = max(0, int(request.query_params.get("offset") or 0))
    except ValueError:
        offset = 0
    raw_limit = request.query_params.get("limit")
    if raw_limit:
        try:
            limit = max(1, min(200, int(raw_limit)))
        except ValueError:
            limit = 50
        items = items[offset : offset + limit]
    elif offset:
        items = items[offset:]
    return items


@router.get(
    "/api/change-reviews/sessions/{session_id}/conflicts/{conflict_id}",
    responses={200: {"model": ConflictDetailResponse}},
)
def session_conflict_detail(
    session_id: str,
    conflict_id: str,
    auth=Depends(current_user),
    db=Depends(get_db),
):
    """冲突详情：成员 Finding、成员各自的 Decision 与 Evidence、以及裁决历史。

    逐级校验 Tenant -> Session -> Conflict -> Member Finding -> Decision -> Evidence；
    任何一层不属于当前会话都按 404 处理，不暴露他租户 ID 是否存在。
    """
    _load_session(db, auth["tenant"], session_id)
    group = db.execute(
        "SELECT * FROM change_review_conflict_groups "
        "WHERE tenant_id=? AND session_id=? AND id=?",
        (auth["tenant"], session_id, conflict_id),
    ).fetchone()
    if not group:
        raise HTTPException(404, "冲突组不存在")

    member_rows = db.execute(
        "SELECT finding_id, role FROM change_review_conflict_members "
        "WHERE tenant_id=? AND conflict_group_id=? ORDER BY role, finding_id",
        (auth["tenant"], conflict_id),
    ).fetchall()
    finding_ids = [str(row["finding_id"]) for row in member_rows]

    findings: dict[str, Any] = {}
    decisions_by_finding: dict[str, list[dict[str, Any]]] = {}
    evidence_by_decision: dict[str, list[dict[str, Any]]] = {}
    if finding_ids:
        placeholders = ",".join("?" for _ in finding_ids)
        for row in db.execute(
            "SELECT id,category,severity,title,description,file_path,start_line,end_line,"
            "quote,verification_status FROM change_review_findings "
            f"WHERE tenant_id=? AND session_id=? AND id IN ({placeholders})",
            (auth["tenant"], session_id, *finding_ids),
        ).fetchall():
            findings[str(row["id"])] = {
                "id": str(row["id"]),
                "category": row["category"],
                "severity": row["severity"],
                "title": row["title"],
                "description": row["description"],
                "filePath": row["file_path"],
                "startLine": row["start_line"],
                "endLine": row["end_line"],
                "quote": row["quote"],
                "verificationStatus": row["verification_status"],
            }
        decision_rows = db.execute(
            "SELECT id,finding_id,decision_run_id,sequence,decision,severity,confidence,stage,"
            "reviewer_execution_id,created_at FROM change_review_decisions "
            f"WHERE tenant_id=? AND session_id=? AND finding_id IN ({placeholders}) "
            "ORDER BY sequence",
            (auth["tenant"], session_id, *finding_ids),
        ).fetchall()
        decision_ids = []
        for row in decision_rows:
            decision_ids.append(str(row["id"]))
            decisions_by_finding.setdefault(str(row["finding_id"]), []).append(
                {
                    "id": str(row["id"]),
                    "decisionRunId": str(row["decision_run_id"]),
                    "sequence": int(row["sequence"] or 0),
                    "verdict": row["decision"],
                    "severity": row["severity"],
                    "confidence": float(row["confidence"])
                    if row["confidence"] is not None
                    else None,
                    "stage": row["stage"],
                    "reviewerExecutionId": str(row["reviewer_execution_id"])
                    if row["reviewer_execution_id"]
                    else None,
                    "createdAt": _stamp(row["created_at"]),
                }
            )
        if decision_ids:
            decision_placeholders = ",".join("?" for _ in decision_ids)
            for row in db.execute(
                "SELECT id,decision_id,file_path,start_line,end_line,quote,evidence_type,"
                "validation_status,excerpt_hash FROM change_review_decision_evidence "
                f"WHERE tenant_id=? AND decision_id IN ({decision_placeholders}) "
                "ORDER BY created_at,id",
                (auth["tenant"], *decision_ids),
            ).fetchall():
                evidence_by_decision.setdefault(str(row["decision_id"]), []).append(
                    {
                        "id": str(row["id"]),
                        "filePath": row["file_path"],
                        "startLine": row["start_line"],
                        "endLine": row["end_line"],
                        "quote": row["quote"],
                        "type": row["evidence_type"],
                        "validationStatus": row["validation_status"],
                        "excerptHash": (row["excerpt_hash"] or "").strip() or None,
                    }
                )

    resolution_rows = db.execute(
        "SELECT * FROM change_review_conflict_resolutions "
        "WHERE tenant_id=? AND conflict_group_id=? AND session_id=? ORDER BY created_at,id",
        (auth["tenant"], conflict_id, session_id),
    ).fetchall()
    resolutions = []
    for row in resolution_rows:
        snapshot = row["evidence_snapshot"]
        if isinstance(snapshot, str):
            try:
                snapshot = json.loads(snapshot)
            except json.JSONDecodeError:
                snapshot = []
        members = db.execute(
            "SELECT finding_id,suggested_verdict,suggested_severity,reason "
            "FROM change_review_conflict_resolution_members "
            "WHERE tenant_id=? AND resolution_id=? ORDER BY finding_id",
            (auth["tenant"], str(row["id"])),
        ).fetchall()
        resolutions.append(
            {
                "id": str(row["id"]),
                "decisionRunId": str(row["decision_run_id"]),
                "conflictType": row["conflict_type"],
                "resolution": row["resolution"],
                "status": row["status"],
                "canonicalFindingId": str(row["canonical_finding_id"])
                if row["canonical_finding_id"]
                else None,
                "rationale": row["rationale"] or "",
                "resolverVersion": row["resolver_version"] or "",
                "createdAt": _stamp(row["created_at"]),
                "evidenceSnapshot": snapshot or [],
                "members": [
                    {
                        "findingId": str(item["finding_id"]),
                        "suggestedVerdict": item["suggested_verdict"],
                        "suggestedSeverity": item["suggested_severity"],
                        "reason": item["reason"] or "",
                    }
                    for item in members
                ],
            }
        )

    return {
        "id": str(group["id"]),
        "sessionId": str(group["session_id"]),
        "conflictType": group["conflict_type"],
        "status": group["status"],
        "canonicalFindingId": str(group["canonical_finding_id"])
        if group["canonical_finding_id"]
        else None,
        "resolution": group["resolution"] or "",
        "resolutionReason": group["resolution_reason"] or "",
        "version": int(group["version"] or 1),
        "createdAt": _stamp(group["created_at"]),
        "resolvedAt": _stamp(group["resolved_at"]) if group["resolved_at"] else None,
        "memberCount": len(member_rows),
        "members": [
            {
                "findingId": str(row["finding_id"]),
                "role": row["role"],
                "finding": findings.get(str(row["finding_id"])),
                "decisions": decisions_by_finding.get(str(row["finding_id"]), []),
                "evidence": [
                    item
                    for decision in decisions_by_finding.get(str(row["finding_id"]), [])
                    for item in evidence_by_decision.get(decision["id"], [])
                ],
            }
            for row in member_rows
        ],
        "resolutions": resolutions,
        "resolutionHistory": resolutions,
        "arbitrations": list_arbitrations(
            db, tenant_id=auth["tenant"], session_id=session_id, conflict_id=conflict_id
        ),
    }


def _arbitration_failure(error: ConflictArbitrationError) -> None:
    detail: Any = str(error)
    if error.latest is not None:
        detail = {"message": str(error), "latest": error.latest}
    raise HTTPException(error.status_code, detail)


@router.get(
    "/api/change-reviews/sessions/{session_id}/conflicts/{conflict_id}/arbitrations",
    responses={200: {"model": list[ConflictArbitration]}},
)
def session_conflict_arbitrations(
    session_id: str,
    conflict_id: str,
    auth=Depends(current_user),
    db=Depends(get_db),
):
    """人工冲突裁决历史（追加式，只读）。"""
    _load_session(db, auth["tenant"], session_id)
    return list_arbitrations(
        db, tenant_id=auth["tenant"], session_id=session_id, conflict_id=conflict_id
    )


@router.post(
    "/api/change-reviews/sessions/{session_id}/conflicts/{conflict_id}/arbitrations",
    responses={200: {"model": ConflictArbitration}},
)
def arbitrate_session_conflict(
    session_id: str,
    conflict_id: str,
    body: ArbitrationRequest,
    request: Request,
    auth=Depends(current_user),
    db=Depends(get_db),
):
    """对冲突组追加一条人工裁决。

    身份只来自认证上下文；``expectedVersion`` 用于乐观锁，版本过期返回 409 并
    附带最新冲突组快照；已终结的冲突组必须先 REOPEN 才能再次裁决。
    """
    _load_session(db, auth["tenant"], session_id)
    try:
        result = arbitrate(
            db,
            tenant_id=auth["tenant"],
            session_id=session_id,
            conflict_id=conflict_id,
            actor_user_id=auth["sub"],
            action=body.action,
            rationale=body.rationale,
            expected_version=body.expected_version,
            canonical_finding_id=body.canonical_finding_id,
            request_id=request.headers.get("X-Request-Id"),
        )
    except ConflictArbitrationError as error:
        _arbitration_failure(error)
        raise
    if not result.get("reused"):
        audit(
            db,
            auth,
            "change_review.conflict_arbitrated",
            "change_review_conflict_group",
            conflict_id,
            {
                "session_id": session_id,
                "action": body.action,
                "status": result.get("status"),
                "new_version": result.get("newVersion"),
            },
        )
        db.commit()
    return result



@router.get(
    "/api/change-reviews/sessions/{session_id}/report",
    responses={200: {"model": SessionReport}},
)
def session_report(session_id: str, auth=Depends(current_user), db=Depends(get_db)):
    _load_session(db, auth["tenant"], session_id)
    return build_report(db, auth["tenant"], session_id)


@router.get(
    "/api/change-reviews/sessions/{session_id}/review-report",
    responses={200: {"model": ReviewReport}},
)
def session_review_report(session_id: str, auth=Depends(current_user), db=Depends(get_db)):
    """完整审查报告：Digest / Reviewer / Finding / Decision / Evidence / 冲突 /
    人工审核 / 验证 / 成本 / 时间线 / 未解决问题。全部来自服务端事实。"""
    _load_session(db, auth["tenant"], session_id)
    return build_review_report(db, auth["tenant"], session_id)


@router.get(
    "/api/change-reviews/sessions/{session_id}/costs",
    responses={200: {"model": SessionCosts}},
)
def session_costs(session_id: str, auth=Depends(current_user), db=Depends(get_db)):
    session = _load_session(db, auth["tenant"], session_id)
    rows = db.execute(
        "SELECT role, prompt_tokens, completion_tokens, cost_usd, status "
        "FROM change_review_agents WHERE tenant_id=? AND session_id=? ORDER BY role",
        (auth["tenant"], session_id),
    ).fetchall()
    return {
        "sessionId": session_id,
        "totalUsd": float(session.get("estimated_cost_usd") or 0),
        "agents": [
            {
                "role": row["role"],
                "status": row["status"],
                "promptTokens": int(row["prompt_tokens"] or 0),
                "completionTokens": int(row["completion_tokens"] or 0),
                "costUsd": float(row["cost_usd"] or 0),
            }
            for row in rows
        ],
    }


@router.get(
    "/api/change-reviews/digest",
    responses={200: {"model": ChangeReviewDigest}},
)
def change_review_digest(auth=Depends(current_user), db=Depends(get_db)):
    """租户级只读汇总；每个数字都由 SQL 聚合得出，前端不再自行拼凑。"""
    tenant = auth["tenant"]

    def count(sql: str) -> int:
        row = db.execute(sql, (tenant,)).fetchone()
        return int(row["n"] or 0) if row else 0

    sessions = count("SELECT COUNT(*) AS n FROM change_review_sessions WHERE tenant_id=?")
    running = count(
        "SELECT COUNT(*) AS n FROM change_review_sessions "
        "WHERE tenant_id=? AND status NOT IN ('completed','failed','cancelled')"
    )
    decisions = count("SELECT COUNT(*) AS n FROM change_review_decisions WHERE tenant_id=?")
    proposed = count(
        "SELECT COUNT(*) AS n FROM change_review_decisions WHERE tenant_id=? AND stage='PROPOSED'"
    )
    validated = count(
        "SELECT COUNT(*) AS n FROM change_review_decisions WHERE tenant_id=? AND stage='VALIDATED'"
    )
    findings = count("SELECT COUNT(*) AS n FROM change_review_findings WHERE tenant_id=?")
    conflicts = count("SELECT COUNT(*) AS n FROM change_review_conflict_groups WHERE tenant_id=?")
    human_decisions = count(
        "SELECT COUNT(*) AS n FROM change_review_human_decisions WHERE tenant_id=?"
    )
    needs_human = count(
        "SELECT COUNT(*) AS n FROM change_review_decisions "
        "WHERE tenant_id=? AND decision='NEEDS_HUMAN'"
    )
    recent = db.execute(
        "SELECT * FROM change_review_sessions WHERE tenant_id=? ORDER BY created_at DESC LIMIT 5",
        (tenant,),
    ).fetchall()
    return {
        "sessions": sessions,
        "runningSessions": running,
        "decisions": {"total": decisions, "proposed": proposed, "validated": validated},
        "findings": findings,
        "conflicts": conflicts,
        "humanDecisions": human_decisions,
        "needsHuman": needs_human,
        "recentSessions": [_session_row(dict(row)) for row in recent],
    }


@router.get(
    "/api/change-reviews/sessions/{session_id}/human-decisions",
    responses={200: {"model": HumanReviewQueue}},
)
def session_human_decisions(
    session_id: str,
    auth=Depends(current_user),
    db=Depends(get_db),
):
    """人工审核队列：待人工处理的决策 + 审核任务 + 已成立的追加式裁决。

    `canSubmit=true` 表示当前用户可直接对已有 assignment 提交裁决；
    `canCreateAssignment=true` 表示该 Decision 需要先创建审核任务。
    UI 不得把 Finding 级 feedback 当成人工裁决。
    """
    _load_session(db, auth["tenant"], session_id)
    return human_review_service.queue(
        db,
        tenant_id=auth["tenant"],
        session_id=session_id,
        user_id=auth["sub"],
    )


def _review_failure(error: HumanReviewError) -> None:
    """把领域异常映射成稳定 HTTP 语义；并发冲突附带最新版本供客户端重读。"""
    detail: Any = str(error)
    if error.latest is not None:
        detail = {"message": str(error), "latest": error.latest}
    raise HTTPException(error.status_code, detail)


@router.get(
    "/api/change-reviews/sessions/{session_id}/human-reviews",
    responses={200: {"model": ReviewQueueResponse}},
)
def list_human_reviews(
    session_id: str,
    request: Request,
    auth=Depends(current_user),
    db=Depends(get_db),
):
    _load_session(db, auth["tenant"], session_id)
    params = request.query_params

    def _int(name: str, default: int) -> int:
        try:
            return int(params.get(name) or default)
        except ValueError:
            return default

    return human_review_service.list_assignments(
        db,
        tenant_id=auth["tenant"],
        session_id=session_id,
        status=params.get("status") or None,
        decision_id=params.get("decisionId") or None,
        assigned_user_id=params.get("assignedUser") or None,
        limit=_int("limit", 50),
        offset=_int("offset", 0),
    )


@router.post(
    "/api/change-reviews/sessions/{session_id}/human-reviews",
    status_code=201,
    responses={201: {"model": ReviewAssignment}},
)
def create_human_review(
    session_id: str,
    body: AssignmentRequest,
    request: Request,
    auth=Depends(current_user),
    db=Depends(get_db),
):
    _load_session(db, auth["tenant"], session_id)
    request_id = request.headers.get("X-Request-Id")
    try:
        assignment = human_review_service.create_assignment(
            db,
            tenant_id=auth["tenant"],
            session_id=session_id,
            decision_id=body.decision_id,
            created_by=auth["sub"],
            assigned_user_id=body.assigned_user_id,
            request_id=request_id,
        )
    except HumanReviewError as error:
        _review_failure(error)
        raise
    audit(
        db, auth, "change_review.review_assignment_created", "change_review_review_assignment",
        assignment["id"], {"session_id": session_id, "decision_id": body.decision_id},
    )
    db.commit()
    return assignment


@router.get(
    "/api/change-reviews/sessions/{session_id}/human-reviews/{assignment_id}",
    responses={200: {"model": ReviewDetailResponse}},
)
def human_review_detail(
    session_id: str,
    assignment_id: str,
    auth=Depends(current_user),
    db=Depends(get_db),
):
    _load_session(db, auth["tenant"], session_id)
    try:
        return human_review_service.detail(
            db, tenant_id=auth["tenant"], session_id=session_id, assignment_id=assignment_id
        )
    except HumanReviewError as error:
        _review_failure(error)
        raise


@router.post(
    "/api/change-reviews/sessions/{session_id}/human-reviews/{assignment_id}/decisions",
    responses={200: {"model": SubmitVerdictResponse}},
)
def submit_human_verdict(
    session_id: str,
    assignment_id: str,
    body: VerdictRequest,
    request: Request,
    auth=Depends(current_user),
    db=Depends(get_db),
):
    """提交人工裁决。

    身份只来自认证上下文；`Idempotency-Key` 由客户端提供（缺省时不重放）。
    人工 ACCEPT 不会直接改 DecisionStage，验证结果见返回的 `validation`。
    """
    _load_session(db, auth["tenant"], session_id)
    request_id = request.headers.get("X-Request-Id")
    idempotency_key = request.headers.get("Idempotency-Key")
    try:
        result = human_review_service.submit_verdict(
            db,
            tenant_id=auth["tenant"],
            session_id=session_id,
            assignment_id=assignment_id,
            actor_user_id=auth["sub"],
            verdict=body.verdict,
            reason=body.reason,
            expected_version=body.expected_version,
            idempotency_key=idempotency_key,
            request_id=request_id,
        )
    except HumanReviewError as error:
        _review_failure(error)
        raise
    if not result.get("replayed"):
        audit(
            db, auth, "change_review.human_verdict_submitted", "change_review_review_assignment",
            assignment_id,
            {
                "session_id": session_id,
                "verdict": body.verdict,
                "validation_status": (result.get("validation") or {}).get("status"),
            },
        )
        db.commit()
    return result


@router.post(
    "/api/change-reviews/sessions/{session_id}/human-reviews/{assignment_id}/withdraw",
    responses={200: {"model": ReviewAssignment}},
)
def withdraw_human_review(
    session_id: str,
    assignment_id: str,
    body: WithdrawRequest,
    request: Request,
    auth=Depends(current_user),
    db=Depends(get_db),
):
    _load_session(db, auth["tenant"], session_id)
    request_id = request.headers.get("X-Request-Id")
    try:
        assignment = human_review_service.withdraw(
            db,
            tenant_id=auth["tenant"],
            session_id=session_id,
            assignment_id=assignment_id,
            actor_user_id=auth["sub"],
            expected_version=body.expected_version,
            reason=body.reason,
            request_id=request_id,
        )
    except HumanReviewError as error:
        _review_failure(error)
        raise
    audit(
        db, auth, "change_review.review_assignment_withdrawn",
        "change_review_review_assignment", assignment_id, {"session_id": session_id},
    )
    db.commit()
    return assignment


@router.get(
    "/api/change-reviews/sessions/{session_id}/human-reviews/{assignment_id}/history",
    responses={200: {"model": ReviewHistoryResponse}},
)
def human_review_history(
    session_id: str,
    assignment_id: str,
    auth=Depends(current_user),
    db=Depends(get_db),
):
    _load_session(db, auth["tenant"], session_id)
    try:
        return human_review_service.history(
            db, tenant_id=auth["tenant"], session_id=session_id, assignment_id=assignment_id
        )
    except HumanReviewError as error:
        _review_failure(error)
        raise


@router.get(
    "/api/change-reviews/sessions/{session_id}/diff",
    responses={200: {"model": SessionDiff}},
)
def session_diff(
    session_id: str,
    auth=Depends(current_user),
    db=Depends(get_db),
):
    """该会话变更的只读 Diff（来自冻结的 digest），供 Diff Viewer 使用。"""
    session = _load_session(db, auth["tenant"], session_id)
    row = db.execute(
        "SELECT digest FROM change_digests WHERE tenant_id=? AND id=?",
        (auth["tenant"], session["digest_id"]),
    ).fetchone()
    raw = row["digest"] if row else None
    if isinstance(raw, str):
        try:
            raw = json.loads(raw)
        except json.JSONDecodeError:
            raw = None
    files: list[dict[str, str]] = []
    for item in (raw or {}).get("files", []) or []:
        if not isinstance(item, dict):
            continue
        diff = item.get("diff")
        if isinstance(diff, str) and diff:
            files.append({"path": str(item.get("path") or ""), "diff": diff})
    return {"sessionId": session_id, "files": files}


@router.get(
    "/api/change-reviews/sessions/{session_id}/events",
    responses={200: {"model": SessionEventFrame, "description": "SSE data: 负载为 SessionEventFrame。"}},
    openapi_extra={
        "responses": {
            "200": {
                "content": {
                    "text/event-stream": {
                        "schema": {"$ref": "#/components/schemas/SessionEventFrame"}
                    }
                }
            }
        }
    },
)
async def session_events(
    session_id: str,
    request: Request,
    auth=Depends(current_user),
    db=Depends(get_db),
):
    """复用 run_events：刷新页面后也能从 after 重建完整时间线。"""
    session = await run_in_threadpool(_load_session, db, auth["tenant"], session_id)
    root_run_id = session.get("root_run_id")
    try:
        after = int(request.query_params.get("after") or 0)
    except ValueError:
        after = 0
    try:
        timeout = max(1, min(120, int(request.query_params.get("timeout") or 30)))
    except ValueError:
        timeout = 30
    deadline = asyncio.get_running_loop().time() + timeout

    def events_since(current: int):
        return db.execute(
            "SELECT sequence,event_type,payload,created_at FROM run_events "
            "WHERE tenant_id=? AND run_id=? AND sequence>? ORDER BY sequence",
            (auth["tenant"], root_run_id, current),
        ).fetchall()

    async def events():
        nonlocal after
        latest = after
        for _ in range(240):
            rows = await run_in_threadpool(events_since, after)
            for row in rows:
                event = {
                    "sequence": int(row["sequence"]),
                    "type": row["event_type"],
                    "payload": json.loads(row["payload"]) if isinstance(row["payload"], str) else (row["payload"] or {}),
                    "createdAt": _stamp(row["created_at"]),
                }
                yield f"event: {row['event_type']}\ndata: {json.dumps(event, ensure_ascii=False, default=str)}\n\n"
                latest = int(row["sequence"])
            after = latest
            terminal = {
                "done",
                "error",
                "execution.run.succeeded",
                "execution.run.failed",
                "execution.run.cancelled",
            }
            if any(row["event_type"] in terminal for row in rows):
                break
            if asyncio.get_running_loop().time() >= deadline:
                yield f"event: timeout\ndata: {json.dumps({'after': after})}\n\n"
                break
            await asyncio.sleep(0.5)

    return StreamingResponse(
        events(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


@router.post(
    "/api/change-reviews/sessions/{session_id}/findings/{finding_id}/feedback",
    responses={200: {"model": FeedbackResponse}},
)
def submit_feedback(
    session_id: str,
    finding_id: str,
    body: FeedbackRequest,
    auth=Depends(current_user),
    db=Depends(get_db),
):
    _load_session(db, auth["tenant"], session_id)
    finding = db.execute(
        "SELECT id FROM change_review_findings WHERE tenant_id=? AND session_id=? AND id=?",
        (auth["tenant"], session_id, finding_id),
    ).fetchone()
    if not finding:
        raise HTTPException(404, "Finding 不存在")
    decision = body.decision.strip().lower()
    if decision not in FEEDBACK_DECISIONS:
        raise HTTPException(400, f"decision 必须是 {sorted(FEEDBACK_DECISIONS)} 之一")
    feedback_id = str(uuid.uuid4())
    db.execute(
        "INSERT INTO change_review_feedback(id,tenant_id,finding_id,created_by,decision,note) "
        "VALUES(?,?,?,?,?,?)",
        (feedback_id, auth["tenant"], finding_id, auth.get("sub") or None, decision, body.note),
    )
    db.execute(
        "UPDATE change_review_findings SET verification_status=? "
        "WHERE tenant_id=? AND id=?",
        ("CONFIRMED" if decision == "accepted" else "REJECTED", auth["tenant"], finding_id),
    )
    audit(
        db, auth, "change_review.feedback", "change_review_finding", finding_id,
        {"session_id": session_id, "decision": decision},
    )
    db.commit()
    return {"id": feedback_id, "findingId": finding_id, "decision": decision}
