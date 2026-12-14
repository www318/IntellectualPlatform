"""IPX Context：时序事实、实体、企业规范、发送前预览与调用快照。"""
from __future__ import annotations

import uuid
from datetime import UTC, date, datetime, time, timedelta
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, ConfigDict, Field

from services.api import context_facts
from services.api.database import get_db
from services.api.entity_acl import visible_aliases_by_entity, visible_entity_ids
from services.api.routers.common import audit, is_admin, require_admin
from services.api.routers.models import (
    ChatContextRequest,
    ContextConventionRequest,
    ContextConventionUpdateRequest,
    EntityAliasRequest,
    EntityMergeRequest,
)
from services.api.security import current_user
from services.context_engine.attachments import (
    AttachmentError,
    ChatAttachment,
    normalize_attachments,
)
from services.context_engine.budget import (
    BudgetItem,
    available_input_budget,
    pack_by_policy,
    resolve_model_limits,
)
from services.context_engine.bundle import estimate_tokens
from services.context_engine.snapshots import (
    list_snapshots,
    load_snapshot,
    load_snapshot_item,
)

router = APIRouter()


# --- response models -------------------------------------------------------
# See costs.py for the pattern: extra="allow" plus response_model_exclude_unset
# keeps the wire format compatible while publishing the shape.


class ContextItemOut(BaseModel):
    model_config = ConfigDict(extra="allow")

    section: str
    source: str
    label: str
    text: str
    why: Any = None
    ref: Any = None


class ContextSectionStat(BaseModel):
    count: int
    dropped: int
    chars: int


class ContextBundleOut(BaseModel):
    generated_at: str
    empty: bool
    model: str
    items: list[ContextItemOut]
    sections: dict[str, ContextSectionStat]
    bill: dict[str, Any]
    errors: dict[str, str]
    trace: dict[str, Any]
    prompt: str


class ContextEvidence(BaseModel):
    model_config = ConfigDict(extra="allow")

    document_id: str
    filename: str | None = None
    page_start: int | None = None
    page_end: int | None = None
    quote: str | None = None


class ContextFact(BaseModel):
    model_config = ConfigDict(extra="allow")

    id: str
    tenant_id: str | None = None
    subject_entity_id: str
    predicate: str
    object_entity_id: str | None = None
    object_literal: str | None = None
    valid_from: Any = None
    valid_to: Any = None
    tx_from: Any = None
    tx_to: Any = None
    status: str | None = None
    confidence: float | None = None
    extractor: str | None = None
    model: str | None = None
    created_at: Any = None
    evidence: list[ContextEvidence] = []


class ContextEntity(BaseModel):
    id: str
    name: str
    type: str
    aliases: list[str] = []


class EntityAliasCreated(BaseModel):
    entity_id: str
    alias: str


class EntityMergeResult(BaseModel):
    model_config = ConfigDict(extra="allow")

    entity_id: str
    source_entity_id: str
    documents: list[dict[str, Any]] | None = None
    aliases: list[dict[str, Any]] | None = None
    name_alias: dict[str, Any] | None = None


class ContextConvention(BaseModel):
    model_config = ConfigDict(extra="allow")

    id: str
    kind: str
    scope: str
    department_id: str | None = None
    agent_id: str | None = None
    project_id: str | None = None
    title: str
    content: str
    priority: int
    status: str
    trust_level: str | None = None
    source_ref: str | None = None
    created_by: str | None = None
    created_at: Any = None
    updated_at: Any = None


class ContextConventionCreated(BaseModel):
    id: str
    kind: str
    scope: str
    title: str
    content: str
    priority: int
    status: str


class ContextConventionUpdated(BaseModel):
    id: str
    title: str | None = None
    content: str | None = None
    priority: int | None = None
    status: str | None = None


class ContextConventionDeleted(BaseModel):
    id: str
    deleted: bool


class ContextPreviewBlocker(BaseModel):
    code: str
    message: str


class ContextAutoSource(BaseModel):
    kind: str
    status: str


class ContextPreview(BaseModel):
    model_config = ConfigDict(extra="allow")

    draft_revision: int
    model: str
    coverage: str
    estimate_method: str
    estimate_note: str
    estimated_tokens: int
    budget_tokens: int
    limits: dict[str, Any]
    attachments: list[dict[str, Any]]
    blockers: list[ContextPreviewBlocker]
    auto_sources: list[ContextAutoSource]
    expires_at: str


class ContextSnapshotSummary(BaseModel):
    model_config = ConfigDict(extra="allow")

    snapshot_id: str
    phase: str
    attempt: int
    invocation_id: str | None = None
    model: str | None = None
    status: str
    coverage: str | None = None
    estimate_method: str | None = None
    estimated_input_tokens: int
    budget_tokens: int
    context_window: int
    max_output_tokens: int
    truncated: bool
    included_count: int
    omitted_count: int
    provider_usage: Any = None
    created_at: str


class ContextSnapshotList(BaseModel):
    run_id: str
    snapshots: list[ContextSnapshotSummary]
    count: int


class ContextSnapshotItemOut(BaseModel):
    model_config = ConfigDict(extra="allow")

    item_id: str
    item_ref: str | None = None
    kind: str
    label: str | None = None
    status: str
    reason_code: str | None = None
    source_version: str | None = None
    content_hash: str | None = None
    estimated_tokens: int
    bytes: int
    chars: int
    line_range: dict[str, int] | None = None
    content: str | None = None
    content_offset: int | None = None
    content_total_chars: int | None = None
    has_more: bool | None = None


class ContextSnapshotDetail(ContextSnapshotSummary):
    items: list[ContextSnapshotItemOut]
    content_retained: bool


@router.get("/api/context/bundle", response_model=ContextBundleOut, response_model_exclude_unset=True)
def get_context_bundle(
    question: str = Query(default="", max_length=2000),
    agent_id: str | None = Query(default=None, max_length=64),
    project_id: str | None = Query(default=None, max_length=64),
    model: str | None = Query(default=None, max_length=80),
    auth=Depends(current_user),
    db=Depends(get_db),
):
    """任务开始时的上下文快照：规范、经验、偏好、事实与技能。

    每一类都标注来源，并说明因预算被省略的条数，便于排查「模型为什么没看到
    某条规范」，而不是只能从生成的答案反推。``bill`` 给出按模型估算的
    token 用量与预算，``why`` 给出每条的命中理由。

    ``project_id`` 只影响项目级经验（E2E-06-04）：不传时不会注入任何项目经验。
    """
    from services.context_engine.bundle import build_context

    return build_context(
        db, auth["tenant"], question, auth.get("sub"), agent_id,
        project_id=project_id, model=model,
    ).to_dict()


@router.get("/api/context/facts", response_model=list[ContextFact], response_model_exclude_unset=True)
def list_facts(
    entity: str | None = Query(default=None, max_length=200),
    predicate: str | None = Query(default=None, max_length=64),
    as_of: date | None = None,
    limit: int = Query(default=50, ge=1, le=200),
    auth=Depends(current_user),
    db=Depends(get_db),
):
    """当前有效事实；``as_of=YYYY-MM-DD`` 查询历史时间点的事实。"""
    moment = datetime.combine(as_of, time.min, tzinfo=UTC) if as_of else None
    return context_facts.list_facts(
        db, auth["tenant"], auth.get("sub"),
        entity=entity, predicate=predicate, as_of=moment, limit=limit,
    )


@router.get("/api/context/entities", response_model=list[ContextEntity], response_model_exclude_unset=True)
def list_entities(
    q: str = Query(default="", max_length=100),
    limit: int = Query(default=20, ge=1, le=100),
    auth=Depends(current_user),
    db=Depends(get_db),
):
    tenant_id = auth["tenant"]
    user_id = auth.get("sub")
    administrator = is_admin(db, auth)
    entity_ids = visible_entity_ids(
        db, tenant_id, user_id, admin=administrator,
    )
    if not entity_ids:
        return []
    aliases_by_entity = visible_aliases_by_entity(
        db, tenant_id, user_id, entity_ids, admin=administrator,
    )
    # Search is evaluated only against the authorized projection. In
    # particular, an inaccessible alias cannot select an otherwise visible
    # entity, and hidden entities never consume LIMIT slots.
    query = q.casefold()
    if query:
        canonical_matches = {
            str(row["id"])
            for row in db.execute(
                "SELECT id FROM entities WHERE tenant_id=? "
                "AND id = ANY(string_to_array(?, ',')::uuid[]) AND name ILIKE ?",
                (tenant_id, ",".join(entity_ids), f"%{q}%"),
            ).fetchall()
        }
        alias_matches = {
            entity_id for entity_id, aliases in aliases_by_entity.items()
            if any(query in alias.casefold() for alias in aliases)
        }
        allowed_ids = list(canonical_matches | alias_matches)
    else:
        allowed_ids = list(entity_ids)
    if not allowed_ids:
        return []
    rows = db.execute(
        "SELECT e.id,e.name,e.entity_type FROM entities e WHERE e.tenant_id=? "
        "AND e.id = ANY(string_to_array(?, ',')::uuid[]) "
        "ORDER BY e.name LIMIT ?",
        (tenant_id, ",".join(allowed_ids), limit),
    ).fetchall()
    return [
        {
            "id": str(row["id"]),
            "name": row["name"],
            "type": row["entity_type"],
            "aliases": aliases_by_entity.get(str(row["id"]), []),
        }
        for row in rows
    ]


@router.post(
    "/api/context/entities/{entity_id}/aliases",
    status_code=201,
    response_model=EntityAliasCreated,
    response_model_exclude_unset=True,
)
def add_entity_alias(
    entity_id: str,
    body: EntityAliasRequest,
    auth=Depends(current_user),
    db=Depends(get_db),
):
    """把另一个写法登记为实体的别名，后续抽取会解析到同一节点。"""
    require_admin(db, auth)
    try:
        context_facts.add_alias(
            db, auth["tenant"], entity_id, body.alias,
            source_document_id=body.source_document_id,
        )
    except LookupError as error:
        raise HTTPException(404, str(error)) from error
    except ValueError as error:
        raise HTTPException(409, str(error)) from error
    audit(db, auth, "context.entity.alias", "entity", entity_id, {"alias": body.alias})
    db.commit()
    return {"entity_id": entity_id, "alias": body.alias}


@router.post(
    "/api/context/entities/{entity_id}/merge",
    response_model=EntityMergeResult,
    response_model_exclude_unset=True,
)
def merge_entity(
    entity_id: str,
    body: EntityMergeRequest,
    auth=Depends(current_user),
    db=Depends(get_db),
):
    """把 source 实体合并进路径中的目标实体，事实与别名一起迁移。"""
    require_admin(db, auth)
    try:
        result = context_facts.merge_entities(
            db, auth["tenant"], entity_id, body.source_entity_id,
            actor_id=auth.get("sub"),
        )
    except LookupError as error:
        raise HTTPException(404, str(error)) from error
    except ValueError as error:
        raise HTTPException(422, str(error)) from error
    audit(db, auth, "context.entity.merge", "entity", entity_id, {
        "source_entity_id": body.source_entity_id, **result,
    })
    db.commit()
    return {"entity_id": entity_id, "source_entity_id": body.source_entity_id, **result}


def _assert_scope_target(db, tenant_id: str, body: ContextConventionRequest) -> None:
    if body.scope == "department":
        row = db.execute(
            "SELECT id FROM departments WHERE tenant_id=? AND id=?", (tenant_id, str(body.department_id)),
        ).fetchone()
        if not row:
            raise HTTPException(422, "Department not found")
    if body.scope == "agent":
        row = db.execute(
            "SELECT id FROM agent_definitions WHERE tenant_id=? AND id=?", (tenant_id, str(body.agent_id)),
        ).fetchone()
        if not row:
            raise HTTPException(422, "Agent not found")


@router.get("/api/context/conventions", response_model=list[ContextConvention], response_model_exclude_unset=True)
def list_conventions(
    include_archived: bool = False,
    auth=Depends(current_user),
    db=Depends(get_db),
):
    """当前用户可见的规范与经验：租户级人人可见，部门级/Agent 级按归属收敛。"""
    from services.context_engine.bundle import list_conventions as visible_conventions

    return visible_conventions(
        db, auth["tenant"], auth.get("sub"), None, include_archived=include_archived,
    )


@router.post(
    "/api/context/conventions",
    status_code=201,
    response_model=ContextConventionCreated,
    response_model_exclude_unset=True,
)
def create_convention(
    body: ContextConventionRequest,
    auth=Depends(current_user),
    db=Depends(get_db),
):
    """新增一条企业规范或历史经验；写入后会常驻注入后续的规划与回答。"""
    require_admin(db, auth)
    _assert_scope_target(db, auth["tenant"], body)
    duplicate = db.execute(
        "SELECT id FROM context_conventions WHERE tenant_id=? AND kind=? AND title=?",
        (auth["tenant"], body.kind, body.title),
    ).fetchone()
    if duplicate:
        raise HTTPException(409, "A convention with this title already exists")
    convention_id = str(uuid.uuid4())
    db.execute(
        "INSERT INTO context_conventions(id,tenant_id,kind,scope,department_id,agent_id,title,content,"
        "priority,created_by) VALUES(?,?,?,?,?,?,?,?,?,?)",
        (
            convention_id, auth["tenant"], body.kind, body.scope,
            str(body.department_id) if body.department_id else None,
            str(body.agent_id) if body.agent_id else None,
            body.title, body.content, body.priority, auth.get("sub"),
        ),
    )
    audit(db, auth, "context.convention.create", "context_convention", convention_id, {
        "kind": body.kind, "scope": body.scope, "title": body.title,
    })
    db.commit()
    return {
        "id": convention_id, "kind": body.kind, "scope": body.scope, "title": body.title,
        "content": body.content, "priority": body.priority, "status": "active",
    }


@router.patch(
    "/api/context/conventions/{convention_id}",
    response_model=ContextConventionUpdated,
    response_model_exclude_unset=True,
)
def update_convention(
    convention_id: str,
    body: ContextConventionUpdateRequest,
    auth=Depends(current_user),
    db=Depends(get_db),
):
    require_admin(db, auth)
    row = db.execute(
        "SELECT id,title FROM context_conventions WHERE tenant_id=? AND id=?",
        (auth["tenant"], convention_id),
    ).fetchone()
    if not row:
        raise HTTPException(404, "Convention not found")
    changes = {key: value for key, value in body.model_dump().items() if value is not None}
    if not changes:
        raise HTTPException(422, "No field to update")
    assignments = ",".join(f"{column}=?" for column in changes)
    db.execute(
        f"UPDATE context_conventions SET {assignments},updated_at=CURRENT_TIMESTAMP "
        "WHERE tenant_id=? AND id=?",
        (*changes.values(), auth["tenant"], convention_id),
    )
    audit(db, auth, "context.convention.update", "context_convention", convention_id, changes)
    db.commit()
    return {"id": convention_id, **changes}


@router.delete(
    "/api/context/conventions/{convention_id}",
    response_model=ContextConventionDeleted,
    response_model_exclude_unset=True,
)
def delete_convention(
    convention_id: str,
    auth=Depends(current_user),
    db=Depends(get_db),
):
    require_admin(db, auth)
    deleted = db.execute(
        "DELETE FROM context_conventions WHERE tenant_id=? AND id=?", (auth["tenant"], convention_id),
    ).rowcount
    if not deleted:
        raise HTTPException(404, "Convention not found")
    audit(db, auth, "context.convention.delete", "context_convention", convention_id, {})
    db.commit()
    return {"id": convention_id, "deleted": True}



# ── 对话上下文：发送前预览与调用级快照 ───────────────────────────────
# 预览不执行任务、不调用模型、不触发付费检索；它只回答「按当前选择能不能发、
# 会被省略什么」。预览成功不构成执行授权，发送时服务端仍会重新校验。

PREVIEW_TTL_SECONDS = 120


class ContextPreviewRequest(BaseModel):
    question: str = Field(min_length=1, max_length=2000)
    model: str | None = Field(default=None, max_length=120)
    model_profile_id: str | None = Field(default=None, max_length=64)
    context: ChatContextRequest | None = None


def _attachment_receipt(attachment: ChatAttachment, status: str, reason: str = "") -> dict[str, Any]:
    receipt = attachment.receipt(status=status, reason_code=reason or None)
    receipt["status"] = status
    receipt["reason_code"] = reason
    return receipt


@router.post("/api/chat/context/preview", response_model=ContextPreview, response_model_exclude_unset=True)
def preview_chat_context(
    body: ContextPreviewRequest,
    auth=Depends(current_user),
    db=Depends(get_db),
):
    """校验来源并给出估算；不创建 run，也不写快照。"""
    try:
        attachments = normalize_attachments(body.context)
    except AttachmentError as error:
        raise HTTPException(
            413 if error.code == "CONTEXT_TOO_LARGE" else 403,
            detail={"code": error.code, "message": error.message},
        ) from None

    limits = resolve_model_limits(body.model)
    budget = available_input_budget(limits, question_tokens=estimate_tokens(body.question))
    packed = pack_by_policy(
        [
            BudgetItem(
                ref=attachment.id,
                kind=attachment.kind,
                label=attachment.label,
                tokens=estimate_tokens(attachment.content),
                # 用户明确选中的材料不允许被静默省略：放不下就报阻塞。
                required=True,
            )
            for attachment in attachments
        ],
        budget,
    )
    status_by_id = {
        entry.item.ref: ("included" if entry.included else "blocked", entry.reason_code)
        for entry in packed.items
    }
    blockers: list[dict[str, str]] = []
    if budget <= 0:
        blockers.append({
            "code": "CONTEXT_TOO_LARGE",
            "message": "模型窗口不足：输出预留与安全余量已占满可用输入空间",
        })
    for entry in packed.omitted:
        blockers.append({
            "code": "CONTEXT_TOO_LARGE",
            "message": f"{entry.item.label or entry.item.kind} 超出本轮预算，请缩小选区或移除材料",
        })
    return {
        "draft_revision": int(getattr(body.context, "draft_revision", 0) or 0),
        "model": limits.model,
        "coverage": "user_attachments_only",
        "estimate_method": "chars_per_model",
        "estimate_note": (
            "只统计用户附件与当前问题；系统提示、工具定义、历史与检索在运行时解析，"
            "不是这里的估算值。"
        ),
        "estimated_tokens": packed.used_tokens + estimate_tokens(body.question),
        "budget_tokens": max(0, budget),
        "limits": limits.as_dict(),
        "attachments": [
            _attachment_receipt(attachment, *status_by_id.get(attachment.id, ("included", "")))
            for attachment in attachments
        ],
        "blockers": blockers,
        "auto_sources": [
            {"kind": "history", "status": "runtime"},
            {"kind": "convention", "status": "runtime"},
            {"kind": "skill", "status": "runtime"},
            {"kind": "retrieval", "status": "runtime"},
        ],
        "expires_at": (datetime.now(UTC) + timedelta(seconds=PREVIEW_TTL_SECONDS)).isoformat(),
    }


@router.get(
    "/api/agent/runs/{run_id}/context-snapshots",
    response_model=ContextSnapshotList,
    response_model_exclude_unset=True,
)
def get_context_snapshots(
    run_id: str,
    auth=Depends(current_user),
    db=Depends(get_db),
):
    """该运行的调用快照摘要；可见性与运行事件接口一致（本租户 + 所有者/管理员）。"""
    from services.api.routers.runs import _authorized_run

    _authorized_run(db, auth, run_id)
    snapshots = list_snapshots(db, auth["tenant"], run_id)
    return {"run_id": run_id, "snapshots": snapshots, "count": len(snapshots)}


@router.get(
    "/api/agent/runs/{run_id}/context-snapshots/{snapshot_id}",
    response_model=ContextSnapshotDetail,
    response_model_exclude_unset=True,
)
def get_context_snapshot(
    run_id: str,
    snapshot_id: str,
    auth=Depends(current_user),
    db=Depends(get_db),
):
    from services.api.routers.runs import _authorized_run

    _authorized_run(db, auth, run_id)
    snapshot = load_snapshot(db, auth["tenant"], run_id, snapshot_id)
    if snapshot is None:
        raise HTTPException(404, "Context snapshot not found")
    # 正文是否返回由保留策略决定：过期或未保留时 content 为 null。
    snapshot["content_retained"] = any(item.get("content") for item in snapshot.get("items") or [])
    return snapshot


@router.get(
    "/api/agent/runs/{run_id}/context-snapshots/{snapshot_id}/items/{item_id}",
    response_model=ContextSnapshotItemOut,
    response_model_exclude_unset=True,
)
def get_context_snapshot_item(
    run_id: str,
    snapshot_id: str,
    item_id: str,
    offset: int = Query(default=0, ge=0),
    limit: int = Query(default=0, ge=0, le=64_000),
    auth=Depends(current_user),
    db=Depends(get_db),
):
    from services.api.routers.runs import _authorized_run

    _authorized_run(db, auth, run_id)
    # 大正文按需分页返回；limit=0 表示一次取完（调用方仍受正文保留策略约束）。
    item = load_snapshot_item(db, auth["tenant"], run_id, snapshot_id, item_id, offset=offset, limit=limit)
    if item is None:
        raise HTTPException(404, "Context snapshot item not found")
    return item
