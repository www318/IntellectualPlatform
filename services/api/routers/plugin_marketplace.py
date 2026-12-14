"""插件市场（PLG-11）：目录、上架提交、审核与发布。

读目录对所有登录用户开放（RLS 已裁剪可见性）；提交、审核、发布、撤回都是
管理面动作，统一 require_admin + 审计。状态推进全部委托
``services.plugin_platform.marketplace``（唯一写入口）。
"""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict

from services.api.database import get_db, is_integrity_error
from services.api.routers.common import audit, require_admin
from services.api.routers.models import (
    MarketplaceDecisionRequest,
    MarketplaceSubmissionRequest,
)
from services.api.security import current_user
from services.plugin_platform import marketplace

router = APIRouter()


# --- response models -------------------------------------------------------
# The marketplace service returns plain dicts, which FastAPI would publish as an
# empty 2xx schema. These models mirror ``marketplace._listing`` /
# ``_submission`` / ``_review``; ``extra="allow"`` plus
# ``response_model_exclude_unset=True`` keeps the JSON wire format unchanged.


class MarketplaceListing(BaseModel):
    """One ``plugin_listings`` row as built by ``marketplace._listing``."""

    model_config = ConfigDict(extra="allow")

    id: str
    plugin_id: str
    title: str
    summary: str
    category: str
    visibility: str
    published: bool
    latest_version_id: str | None = None
    publisher: str
    created_at: Any = None
    updated_at: Any = None


class MarketplaceSubmission(BaseModel):
    """One ``plugin_submissions`` row as built by ``marketplace._submission``."""

    model_config = ConfigDict(extra="allow")

    id: str
    plugin_id: str
    version_id: str | None = None
    status: str
    note: str
    decided_by: str | None = None
    decided_at: Any = None
    created_at: Any = None
    updated_at: Any = None


class MarketplaceReview(BaseModel):
    """One ``plugin_reviews`` row as built by ``marketplace._review``."""

    model_config = ConfigDict(extra="allow")

    id: str
    submission_id: str
    actor: str | None = None
    action: str
    note: str
    created_at: Any = None


class MarketplaceSubmissionDetail(MarketplaceSubmission):
    """``GET /submissions/{id}``: the submission row plus its review timeline."""

    reviews: list[MarketplaceReview]


#: 提交 / 决策允许携带幂等键；语义由状态机保证（重复同决策返回原行），
#: 这里只把它记进审计，便于对账。
IDEMPOTENCY_NOTE = "idempotency_key"


def _idempotency(idempotency_key: str | None) -> str:
    return idempotency_key or ""


@router.get(
    "/api/plugin-marketplace/listings",
    response_model=list[MarketplaceListing], response_model_exclude_unset=True,
)
def list_listings(
    q: str = "", category: str = "", visibility: str = "",
    auth=Depends(current_user), db=Depends(get_db),
):
    """市场目录：published 行（本租户 + 跨租户 public）。"""
    try:
        listings = marketplace.list_listings(
            db, auth["tenant"], q=q, category=category,
        )
    except marketplace.MarketplaceError as error:
        raise HTTPException(error.status, str(error)) from None
    if visibility:
        listings = [item for item in listings if item["visibility"] == visibility]
    return listings


@router.get(
    "/api/plugin-marketplace/listings/{listing_id}",
    response_model=MarketplaceListing, response_model_exclude_unset=True,
)
def get_listing(
    listing_id: str, auth=Depends(current_user), db=Depends(get_db),
):
    listing = marketplace.get_listing(db, auth["tenant"], listing_id)
    if not listing or not listing["published"]:
        raise HTTPException(404, "Listing not found")
    return listing


@router.get(
    "/api/plugin-marketplace/submissions",
    response_model=list[MarketplaceSubmission], response_model_exclude_unset=True,
)
def list_submissions(
    status: str = "", auth=Depends(current_user), db=Depends(get_db),
):
    """上架审核队列（管理面）。"""
    require_admin(db, auth)
    return marketplace.list_submissions(db, auth["tenant"], status=status)


@router.post(
    "/api/plugin-marketplace/submissions", status_code=201,
    response_model=MarketplaceSubmission, response_model_exclude_unset=True,
)
def create_submission(
    body: MarketplaceSubmissionRequest,
    auth=Depends(current_user), db=Depends(get_db),
):
    require_admin(db, auth)
    # 提交的插件必须属于本租户（RLS 兜底，这里给明确的 404）。
    plugin = db.execute(
        "SELECT id, key FROM plugins WHERE id = ? AND tenant_id = ?",
        (body.plugin_id, auth["tenant"]),
    ).fetchone()
    if not plugin:
        raise HTTPException(404, "Plugin not found")
    if body.version_id:
        version = db.execute(
            "SELECT id FROM plugin_versions "
            "WHERE id = ? AND tenant_id = ? AND plugin_id = ?",
            (body.version_id, auth["tenant"], body.plugin_id),
        ).fetchone()
        if not version:
            raise HTTPException(404, "Plugin version not found")
    try:
        submission = marketplace.create_submission(
            db, tenant_id=auth["tenant"], plugin_id=body.plugin_id,
            version_id=body.version_id, note=body.note or "",
            actor=auth["sub"],
        )
    except marketplace.MarketplaceError as error:
        raise HTTPException(error.status, str(error)) from None
    except Exception as error:
        db.rollback()
        if is_integrity_error(error):
            raise HTTPException(409, "conflicting submission") from None
        raise
    audit(db, auth, "plugin.marketplace.submit", "plugin", body.plugin_id,
          {"submission_id": submission["id"], "version_id": body.version_id})
    db.commit()
    return submission


@router.get(
    "/api/plugin-marketplace/submissions/{submission_id}",
    response_model=MarketplaceSubmissionDetail, response_model_exclude_unset=True,
)
def get_submission(
    submission_id: str, auth=Depends(current_user), db=Depends(get_db),
):
    require_admin(db, auth)
    submission = marketplace.get_submission(db, auth["tenant"], submission_id)
    if not submission:
        raise HTTPException(404, "Submission not found")
    return {
        **submission,
        "reviews": marketplace.submission_reviews(
            db, auth["tenant"], submission_id,
        ),
    }


@router.post(
    "/api/plugin-marketplace/submissions/{submission_id}/decision",
    response_model=MarketplaceSubmission, response_model_exclude_unset=True,
)
def decide_submission(
    submission_id: str, body: MarketplaceDecisionRequest,
    idempotency_key: str | None = None,
    auth=Depends(current_user), db=Depends(get_db),
):
    """approved / rejected；重复同一决策幂等返回（不重复写审计时间线）。"""
    require_admin(db, auth)
    before = marketplace.get_submission(db, auth["tenant"], submission_id)
    if not before:
        raise HTTPException(404, "Submission not found")
    try:
        submission = marketplace.decide_submission(
            db, tenant_id=auth["tenant"], submission_id=submission_id,
            decision=body.decision, actor=auth["sub"], note=body.note or "",
        )
    except marketplace.MarketplaceError as error:
        raise HTTPException(error.status, str(error)) from None
    if submission["status"] != before["status"]:
        audit(db, auth, "plugin.marketplace.decide", "plugin",
              submission["plugin_id"], {
                  "submission_id": submission_id,
                  "decision": body.decision,
                  IDEMPOTENCY_NOTE: _idempotency(idempotency_key),
              })
    db.commit()
    return submission


@router.post(
    "/api/plugin-marketplace/submissions/{submission_id}/publish",
    response_model=MarketplaceSubmission, response_model_exclude_unset=True,
)
def publish_submission(
    submission_id: str, idempotency_key: str | None = None,
    visibility: str = "tenant",
    auth=Depends(current_user), db=Depends(get_db),
):
    """approved → published：目录立即可见、可从市场安装。

    ``visibility=public`` 时其他租户也能在目录里看到该条目。
    """
    require_admin(db, auth)
    if visibility not in ("tenant", "public"):
        raise HTTPException(400, "visibility must be tenant or public")
    before = marketplace.get_submission(db, auth["tenant"], submission_id)
    if not before:
        raise HTTPException(404, "Submission not found")
    try:
        submission = marketplace.publish_submission(
            db, tenant_id=auth["tenant"], submission_id=submission_id,
            actor=auth["sub"], visibility=visibility,
        )
    except marketplace.MarketplaceError as error:
        raise HTTPException(error.status, str(error)) from None
    if submission["status"] != before["status"]:
        audit(db, auth, "plugin.marketplace.publish", "plugin",
              submission["plugin_id"], {
                  "submission_id": submission_id,
                  IDEMPOTENCY_NOTE: _idempotency(idempotency_key),
              })
    db.commit()
    return submission


@router.post(
    "/api/plugin-marketplace/submissions/{submission_id}/withdraw",
    response_model=MarketplaceSubmission, response_model_exclude_unset=True,
)
def withdraw_submission(
    submission_id: str, auth=Depends(current_user), db=Depends(get_db),
):
    require_admin(db, auth)
    before = marketplace.get_submission(db, auth["tenant"], submission_id)
    if not before:
        raise HTTPException(404, "Submission not found")
    try:
        submission = marketplace.withdraw_submission(
            db, tenant_id=auth["tenant"], submission_id=submission_id,
            actor=auth["sub"],
        )
    except marketplace.MarketplaceError as error:
        raise HTTPException(error.status, str(error)) from None
    if submission["status"] != before["status"]:
        audit(db, auth, "plugin.marketplace.withdraw", "plugin",
              submission["plugin_id"], {"submission_id": submission_id})
    db.commit()
    return submission
