"""KG-13 Memory × Knowledge Graph 集成层 HTTP API。

只暴露集成层能力，不暴露图谱底层写操作；Graph 读取一律经过 ``graph_acl``，
Memory 读取一律校验所有者，映射不得扩大任何一侧的访问权限（C7）。
"""
from __future__ import annotations

from datetime import datetime
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, ConfigDict, Field

from services.api import graph_acl
from services.api.database import get_db
from services.api.routers.common import audit, is_admin, require_admin
from services.api.security import current_user
from services.knowledge_graph.memory_integration import repository
from services.knowledge_graph.memory_integration.errors import (
    CrossTenantError,
    DuplicateMappingError,
    EntityUnavailableError,
    InvalidTransitionError,
    MappingError,
    MappingNotFoundError,
    MemoryUnavailableError,
    ProvenanceAccessDeniedError,
    ProvenanceError,
    ProvenanceNotFoundError,
    SourceNotFoundError,
)
from services.knowledge_graph.memory_integration.mapping_service import (
    MemoryEntityMappingService,
)
from services.knowledge_graph.memory_integration.provenance import MemoryProvenanceService
from services.knowledge_graph.memory_integration.temporal import TemporalQueryService

router = APIRouter()
_service = MemoryEntityMappingService()
_provenance = MemoryProvenanceService()
_temporal = TemporalQueryService()


class MemoryLinkCreateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    memory_id: str = Field(min_length=8, max_length=64)
    entity_id: str = Field(min_length=8, max_length=64)
    link_type: str = Field(default="MANUAL", max_length=16)
    confidence: float | None = Field(default=None, ge=0, le=1)
    evidence_ref: str | None = Field(default=None, max_length=64)
    matched_value: str = Field(default="", max_length=200)
    reason: str = Field(default="", max_length=500)


class MemoryLinkReasonRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    reason: str = Field(default="", max_length=500)


class MemoryLinkCandidatesRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    memory_id: str = Field(min_length=8, max_length=64)
    limit: int = Field(default=10, ge=1, le=50)
    reason: str = Field(default="", max_length=500)


class MemoryProvenanceCreateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    memory_id: str = Field(min_length=8, max_length=64)
    source_type: str = Field(min_length=2, max_length=24)
    source_id: str = Field(min_length=8, max_length=64)
    source_version: int | None = Field(default=None, ge=0)
    relation_type: str = Field(default="EXTRACTED_FROM", max_length=24)
    extraction_method: str = Field(default="manual", max_length=24)
    extraction_run_id: str | None = Field(default=None, max_length=64)
    excerpt: str = Field(default="", max_length=2000)
    reason: str = Field(default="", max_length=500)


class MemoryProvenanceReasonRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    reason: str = Field(default="", max_length=500)


# --- response models -------------------------------------------------------
# Handlers return plain dicts (or dataclass ``as_dict()`` views), which FastAPI
# documents as an empty schema. Declaring the shape publishes it in the
# OpenAPI snapshot. ``extra="allow"`` plus ``response_model_exclude_unset``
# keeps the wire format unchanged; timestamps stay ``Any`` because the list
# endpoints return raw row datetimes while write/detail endpoints return ISO
# strings.


class MappingCandidateView(BaseModel):
    """One Memory -> Entity match candidate (``MappingCandidate.as_dict()``)."""

    model_config = ConfigDict(extra="allow")

    entity_id: str
    name: str
    entity_type: str
    status: str
    link_type: str
    match_basis: str
    matched_value: str
    confidence: float
    ambiguous: bool = False
    redirected_from: str | None = None


class MappingCandidateList(BaseModel):
    model_config = ConfigDict(extra="allow")

    memory_id: str
    items: list[MappingCandidateView]


class LinkEntityBrief(BaseModel):
    """Joined entity summary attached to a mapping view."""

    model_config = ConfigDict(extra="allow")

    id: str
    name: str
    entity_type: str
    status: str


class LinkMemoryBrief(BaseModel):
    """Joined memory summary; ``content`` is only present when included."""

    model_config = ConfigDict(extra="allow")

    id: str
    kind: str
    status: str
    content: str = ""


class MemoryLinkView(BaseModel):
    """``memory_entity_links`` row, optionally enriched with its endpoints."""

    model_config = ConfigDict(extra="allow")

    id: str
    tenant_id: str
    memory_id: str
    entity_id: str
    link_type: str
    confidence: float
    status: str
    match_basis: str
    matched_value: str
    evidence_ref: str | None = None
    created_by: str | None = None
    created_at: Any = None
    updated_at: Any = None
    superseded_by: str | None = None
    entity: LinkEntityBrief | None = None
    memory: LinkMemoryBrief | None = None


class MemoryLinkList(BaseModel):
    """Memory-scoped or entity-scoped mapping list (filtered after ACL)."""

    model_config = ConfigDict(extra="allow")

    items: list[MemoryLinkView]
    total: int


class MemoryLinkPage(BaseModel):
    """Governance listing page of mappings."""

    model_config = ConfigDict(extra="allow")

    items: list[MemoryLinkView]
    total: int
    limit: int
    offset: int


class MemoryLinkCandidatesCreated(BaseModel):
    model_config = ConfigDict(extra="allow")

    items: list[MemoryLinkView]
    created: int


class MemoryProvenanceRecord(BaseModel):
    """``memory_provenance`` row (``MemoryProvenance.as_dict()``)."""

    model_config = ConfigDict(extra="allow")

    id: str
    tenant_id: str
    memory_id: str
    source_type: str
    source_id: str
    source_version: int | None = None
    relation_type: str
    extraction_method: str
    extraction_run_id: str | None = None
    excerpt: str = ""
    status: str
    created_by: str | None = None
    created_at: Any = None
    updated_at: Any = None
    superseded_by: str | None = None


class MemoryProvenanceView(MemoryProvenanceRecord):
    """Provenance row with re-checked source visibility metadata."""

    model_config = ConfigDict(extra="allow")

    source_exists: bool
    accessible: bool
    valid: bool
    source_label: str = ""


class EntityMemoryProvenanceView(MemoryProvenanceView):
    """Entity-side provenance row; adds the owning memory's kind."""

    model_config = ConfigDict(extra="allow")

    memory_kind: str


class MemoryProvenanceList(BaseModel):
    model_config = ConfigDict(extra="allow")

    memory_id: str
    items: list[MemoryProvenanceView]
    total: int


class EntityProvenanceList(BaseModel):
    model_config = ConfigDict(extra="allow")

    entity_id: str
    items: list[EntityMemoryProvenanceView]
    total: int


class TemporalCitation(BaseModel):
    """Document citation attached to a temporal fact item."""

    model_config = ConfigDict(extra="allow")

    document_id: str
    filename: str = ""


class TemporalItemView(BaseModel):
    """Unified temporal entry (Memory / Fact / Relation projection)."""

    model_config = ConfigDict(extra="allow")

    kind: str
    id: str
    status: str
    content: str = ""
    subject_id: str | None = None
    object_id: str | None = None
    predicate: str = ""
    confidence: float | None = None
    owner_id: str | None = None
    valid_from: Any = None
    valid_to: Any = None
    tx_from: Any = None
    tx_to: Any = None
    access_scope: str = ""
    temporal_source: str = ""
    history_complete: bool = True
    citations: list[TemporalCitation] = []
    superseded_by: str | None = None
    # History endpoints annotate effective/current state; other views omit them.
    effective: bool | None = None
    is_current: bool | None = None


class TemporalQueryWindow(BaseModel):
    """Echo of the effective real-world / system-known query instants."""

    model_config = ConfigDict(extra="allow")

    valid_at: Any = None
    known_at: Any = None
    entity_id: str | None = None


class TemporalCounts(BaseModel):
    model_config = ConfigDict(extra="allow")

    facts: int
    memories: int
    relations: int


class TemporalCompleteness(BaseModel):
    model_config = ConfigDict(extra="allow")

    facts: bool
    memories: bool
    relations: bool


class TemporalQueryResult(BaseModel):
    model_config = ConfigDict(extra="allow")

    query: TemporalQueryWindow
    semantics: str
    items: list[TemporalItemView]
    counts: TemporalCounts
    history_complete: TemporalCompleteness


class MemoryHistoryResult(BaseModel):
    model_config = ConfigDict(extra="allow")

    memory_id: str
    owner_id: str
    semantics: str
    items: list[TemporalItemView]
    total: int


class EntityHistoryResult(BaseModel):
    model_config = ConfigDict(extra="allow")

    entity_id: str
    semantics: str
    facts: list[TemporalItemView]
    relations: list[TemporalItemView]
    memories: list[TemporalItemView]
    history_complete: TemporalCompleteness


class TemporalDiffResult(BaseModel):
    model_config = ConfigDict(extra="allow")

    entity_id: str
    start_time: Any = None
    end_time: Any = None
    known_at_start: Any = None
    known_at_end: Any = None
    semantics: str
    added: list[TemporalItemView]
    removed: list[TemporalItemView]
    unchanged: int


def _http(error: Exception) -> HTTPException:
    if isinstance(error, ProvenanceAccessDeniedError):
        return HTTPException(403, str(error))
    if isinstance(error, (SourceNotFoundError, ProvenanceNotFoundError)):
        return HTTPException(404, str(error))
    if isinstance(error, ProvenanceError):
        return HTTPException(422, str(error))
    if isinstance(error, DuplicateMappingError):
        return HTTPException(409, str(error))
    if isinstance(error, InvalidTransitionError):
        return HTTPException(422, str(error))
    if isinstance(error, MappingError):
        # 跨租户、实体不可用、记忆不可用一律 404，不泄露对象存在性。
        status = 404 if isinstance(
            error, (CrossTenantError, EntityUnavailableError, MemoryUnavailableError),
        ) else 422
        return HTTPException(status, str(error))
    if isinstance(error, LookupError):
        return HTTPException(404, "mapping not found")
    return HTTPException(500, "mapping operation failed")


def _link_view(link: dict, entity: dict | None, memory: dict | None, *, include_content: bool) -> dict:
    view = dict(link)
    if entity is not None:
        view["entity"] = entity
    if memory is not None:
        view["memory"] = {
            "id": memory["id"],
            "kind": memory["kind"],
            "status": memory["status"],
            **({"content": memory["content"]} if include_content else {}),
        }
    return view


@router.get(
    "/api/knowledge-graph/memory-links/candidates",
    response_model=MappingCandidateList,
    response_model_exclude_unset=True,
)
def list_mapping_candidates(
    memory_id: str = Query(min_length=8, max_length=64),
    limit: int = Query(default=10, ge=1, le=50),
    auth=Depends(current_user),
    db=Depends(get_db),
):
    """解析候选（不写库）。记忆所有者或租户管理员可读。"""
    memory = repository.fetch_memory(db, auth["tenant"], memory_id)
    if memory is None:
        raise HTTPException(404, "memory not found")
    if not is_admin(db, auth) and str(memory["user_id"]) != str(auth.get("sub")):
        raise HTTPException(403, "memory belongs to another user")
    try:
        candidates = _service.resolve_candidates(db, auth["tenant"], memory_id, limit=limit)
    except Exception as error:  # noqa: BLE001 - 统一映射为 4xx
        raise _http(error) from error
    return {"memory_id": memory_id, "items": [item.as_dict() for item in candidates]}


@router.post(
    "/api/knowledge-graph/memory-links/candidates",
    status_code=201,
    response_model=MemoryLinkCandidatesCreated,
    response_model_exclude_unset=True,
)
def create_mapping_candidates(
    body: MemoryLinkCandidatesRequest,
    auth=Depends(current_user),
    db=Depends(get_db),
):
    """把非歧义候选落成 PENDING 映射；歧义候选必须人工处理。"""
    require_admin(db, auth)
    try:
        links = _service.create_candidates(
            db, auth["tenant"], body.memory_id, actor_id=auth.get("sub"),
            limit=body.limit, reason=body.reason,
        )
    except Exception as error:  # noqa: BLE001
        raise _http(error) from error
    audit(db, auth, "knowledge_graph.memory_link.candidates", "memory", body.memory_id,
          {"created": len(links)})
    return {"items": [link.as_dict() for link in links], "created": len(links)}


@router.get(
    "/api/knowledge-graph/memory-links",
    response_model=MemoryLinkPage,
    response_model_exclude_unset=True,
)
def list_memory_links(
    status: str | None = Query(default=None),
    memory_id: str | None = Query(default=None),
    entity_id: str | None = Query(default=None),
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    auth=Depends(current_user),
    db=Depends(get_db),
):
    """治理视角的映射列表；仅租户管理员可读。"""
    require_admin(db, auth)
    try:
        page = _service.list_links(
            db, auth["tenant"], memory_id=memory_id, entity_id=entity_id,
            status=status, limit=limit, offset=offset,
        )
    except Exception as error:  # noqa: BLE001
        raise _http(error) from error
    entities = repository.entity_briefs(
        db, auth["tenant"], [item["entity_id"] for item in page["items"]],
    )
    memories = repository.memory_briefs(
        db, auth["tenant"], [item["memory_id"] for item in page["items"]],
    )
    page["items"] = [
        _link_view(
            item, entities.get(item["entity_id"]), memories.get(item["memory_id"]),
            include_content=True,
        )
        for item in page["items"]
    ]
    return page


@router.get(
    "/api/knowledge-graph/memory-links/{link_id}",
    response_model=MemoryLinkView,
    response_model_exclude_unset=True,
)
def get_memory_link(link_id: str, auth=Depends(current_user), db=Depends(get_db)):
    require_admin(db, auth)
    try:
        link = _service.get_link(db, auth["tenant"], link_id)
    except Exception as error:  # noqa: BLE001
        raise _http(error) from error
    entities = repository.entity_briefs(db, auth["tenant"], [link.entity_id])
    memories = repository.memory_briefs(db, auth["tenant"], [link.memory_id])
    return _link_view(
        link.as_dict(), entities.get(link.entity_id), memories.get(link.memory_id),
        include_content=True,
    )


@router.post(
    "/api/knowledge-graph/memory-links",
    status_code=201,
    response_model=MemoryLinkView,
    response_model_exclude_unset=True,
)
def create_memory_link(
    body: MemoryLinkCreateRequest,
    auth=Depends(current_user),
    db=Depends(get_db),
):
    """手工建立映射（始终 PENDING）。"""
    require_admin(db, auth)
    try:
        link = _service.create_mapping(
            db, auth["tenant"], body.memory_id, body.entity_id, body.link_type,
            actor_id=auth.get("sub"), confidence=body.confidence,
            evidence_ref=body.evidence_ref, matched_value=body.matched_value,
            reason=body.reason,
        )
    except Exception as error:  # noqa: BLE001
        raise _http(error) from error
    audit(db, auth, "knowledge_graph.memory_link.create", "memory_entity_link", link.id,
          link.as_dict())
    return link.as_dict()


def _transition(link_id: str, body: MemoryLinkReasonRequest, action: str, auth, db):
    require_admin(db, auth)
    try:
        if action == "confirm":
            link = _service.confirm_mapping(
                db, auth["tenant"], link_id, auth.get("sub"), body.reason,
            )
        elif action == "reject":
            link = _service.reject_mapping(
                db, auth["tenant"], link_id, auth.get("sub"), body.reason,
            )
        else:
            link = _service.revoke_mapping(
                db, auth["tenant"], link_id, auth.get("sub"), body.reason,
            )
    except Exception as error:  # noqa: BLE001
        raise _http(error) from error
    audit(db, auth, f"knowledge_graph.memory_link.{action}", "memory_entity_link",
          link.id, link.as_dict())
    return link.as_dict()


@router.post(
    "/api/knowledge-graph/memory-links/{link_id}/confirm",
    response_model=MemoryLinkView,
    response_model_exclude_unset=True,
)
def confirm_memory_link(
    link_id: str,
    body: MemoryLinkReasonRequest,
    auth=Depends(current_user),
    db=Depends(get_db),
):
    return _transition(link_id, body, "confirm", auth, db)


@router.post(
    "/api/knowledge-graph/memory-links/{link_id}/reject",
    response_model=MemoryLinkView,
    response_model_exclude_unset=True,
)
def reject_memory_link(
    link_id: str,
    body: MemoryLinkReasonRequest,
    auth=Depends(current_user),
    db=Depends(get_db),
):
    return _transition(link_id, body, "reject", auth, db)


@router.post(
    "/api/knowledge-graph/memory-links/{link_id}/revoke",
    response_model=MemoryLinkView,
    response_model_exclude_unset=True,
)
def revoke_memory_link(
    link_id: str,
    body: MemoryLinkReasonRequest,
    auth=Depends(current_user),
    db=Depends(get_db),
):
    return _transition(link_id, body, "revoke", auth, db)


@router.get(
    "/api/memories/{memory_id}/entities",
    response_model=MemoryLinkList,
    response_model_exclude_unset=True,
)
def list_memory_entities(
    memory_id: str,
    auth=Depends(current_user),
    db=Depends(get_db),
):
    """记忆关联的实体；实体仍需通过 Graph ACL，不可见的实体直接过滤掉。"""
    memory = repository.fetch_memory(db, auth["tenant"], memory_id)
    if memory is None:
        raise HTTPException(404, "memory not found")
    admin = is_admin(db, auth)
    if not admin and str(memory["user_id"]) != str(auth.get("sub")):
        raise HTTPException(403, "memory belongs to another user")
    page = _service.list_links(
        db, auth["tenant"], memory_id=memory_id, limit=200, offset=0,
    )
    entity_ids = [item["entity_id"] for item in page["items"]]
    visible = graph_acl.filter_visible_nodes(
        db, auth["tenant"], auth.get("sub"), entity_ids, admin=admin,
    )
    entities = repository.entity_briefs(db, auth["tenant"], entity_ids)
    items = [
        _link_view(item, entities.get(item["entity_id"]), None, include_content=False)
        for item in page["items"] if item["entity_id"] in visible
    ]
    return {"items": items, "total": len(items)}


@router.get(
    "/api/knowledge-graph/entities/{entity_id}/memories",
    response_model=MemoryLinkList,
    response_model_exclude_unset=True,
)
def list_entity_memories(
    entity_id: str,
    auth=Depends(current_user),
    db=Depends(get_db),
):
    """实体关联的记忆；**只返回调用者自己拥有**的记忆，避免经由实体泄漏他人私有内容。"""
    admin = is_admin(db, auth)
    if not graph_acl.can_read_entity(
        db, auth["tenant"], auth.get("sub"), entity_id, admin=admin,
    ):
        raise HTTPException(404, "entity not found")
    page = _service.list_links(
        db, auth["tenant"], entity_id=entity_id, limit=200, offset=0,
    )
    memories = repository.memory_briefs(
        db, auth["tenant"], [item["memory_id"] for item in page["items"]],
    )
    caller = str(auth.get("sub"))
    items = [
        _link_view(
            item, None, memories.get(item["memory_id"]), include_content=True,
        )
        for item in page["items"]
        if str((memories.get(item["memory_id"]) or {}).get("user_id")) == caller
    ]
    return {"items": items, "total": len(items)}


# ---------------------------------------------------------------- KG-13-03 Provenance


@router.post(
    "/api/knowledge-graph/memory-provenance",
    status_code=201,
    response_model=MemoryProvenanceRecord,
    response_model_exclude_unset=True,
)
def create_memory_provenance(
    body: MemoryProvenanceCreateRequest,
    auth=Depends(current_user),
    db=Depends(get_db),
):
    """登记 Memory 的来源；重复请求幂等，来源版本变化时保留历史。"""
    require_admin(db, auth)
    try:
        provenance = _provenance.create_provenance(
            db, auth["tenant"], body.memory_id, body.source_type, body.source_id,
            actor_id=auth.get("sub"), source_version=body.source_version,
            relation_type=body.relation_type, extraction_method=body.extraction_method,
            extraction_run_id=body.extraction_run_id, excerpt=body.excerpt,
            reason=body.reason,
        )
    except Exception as error:  # noqa: BLE001
        raise _http(error) from error
    audit(db, auth, "knowledge_graph.memory_provenance.create", "memory_provenance",
          provenance.id, provenance.as_dict())
    return provenance.as_dict()


@router.post(
    "/api/knowledge-graph/memory-provenance/{provenance_id}/revoke",
    response_model=MemoryProvenanceRecord,
    response_model_exclude_unset=True,
)
def revoke_memory_provenance(
    provenance_id: str,
    body: MemoryProvenanceReasonRequest,
    auth=Depends(current_user),
    db=Depends(get_db),
):
    """撤销来源引用；历史保留，不物理删除。"""
    require_admin(db, auth)
    try:
        provenance = _provenance.revoke_provenance(
            db, auth["tenant"], provenance_id, auth.get("sub"), body.reason,
        )
    except Exception as error:  # noqa: BLE001
        raise _http(error) from error
    audit(db, auth, "knowledge_graph.memory_provenance.revoke", "memory_provenance",
          provenance.id, provenance.as_dict())
    return provenance.as_dict()


@router.get(
    "/api/memories/{memory_id}/provenance",
    response_model=MemoryProvenanceList,
    response_model_exclude_unset=True,
)
def list_memory_provenance(
    memory_id: str,
    auth=Depends(current_user),
    db=Depends(get_db),
):
    """Memory 的来源列表；逐条重新校验来源访问权，Provenance 不授予访问权限。"""
    admin = is_admin(db, auth)
    try:
        return _provenance.get_memory_sources(
            db, auth["tenant"], memory_id, user_id=auth.get("sub"), admin=admin,
        )
    except Exception as error:  # noqa: BLE001
        raise _http(error) from error


@router.get(
    "/api/knowledge-graph/entities/{entity_id}/provenance",
    response_model=EntityProvenanceList,
    response_model_exclude_unset=True,
)
def list_entity_provenance(
    entity_id: str,
    auth=Depends(current_user),
    db=Depends(get_db),
):
    """实体关联记忆的来源；实体必须可见，且只返回调用者自己的记忆。"""
    admin = is_admin(db, auth)
    if not graph_acl.can_read_entity(
        db, auth["tenant"], auth.get("sub"), entity_id, admin=admin,
    ):
        raise HTTPException(404, "entity not found")
    try:
        return _provenance.get_entity_provenance(
            db, auth["tenant"], entity_id, user_id=auth.get("sub"), admin=admin,
        )
    except Exception as error:  # noqa: BLE001
        raise _http(error) from error


# ---------------------------------------------------------------- KG-13-04 Temporal


@router.get(
    "/api/knowledge-graph/temporal/query",
    response_model=TemporalQueryResult,
    response_model_exclude_unset=True,
)
def temporal_query(
    valid_at: datetime | None = Query(default=None),
    known_at: datetime | None = Query(default=None),
    entity_id: str | None = Query(default=None),
    limit: int = Query(default=50, ge=1, le=200),
    auth=Depends(current_user),
    db=Depends(get_db),
):
    """统一时间视图：现实有效时间 + 系统认知时间；ACL 在返回前执行。"""
    try:
        return _temporal.query_knowledge_at(
            db, auth["tenant"], valid_at=valid_at, known_at=known_at,
            entity_id=entity_id, user_id=auth.get("sub"),
            admin=is_admin(db, auth), limit=limit,
        )
    except Exception as error:  # noqa: BLE001
        raise _http(error) from error


@router.get(
    "/api/memories/{memory_id}/history",
    response_model=MemoryHistoryResult,
    response_model_exclude_unset=True,
)
def memory_history(
    memory_id: str,
    auth=Depends(current_user),
    db=Depends(get_db),
):
    """记忆版本链；仅所有者可读。"""
    try:
        return _temporal.get_memory_history(
            db, auth["tenant"], memory_id, user_id=auth.get("sub"),
        )
    except Exception as error:  # noqa: BLE001
        raise _http(error) from error


@router.get(
    "/api/knowledge-graph/entities/{entity_id}/history",
    response_model=EntityHistoryResult,
    response_model_exclude_unset=True,
)
def entity_history(
    entity_id: str,
    limit: int = Query(default=100, ge=1, le=200),
    auth=Depends(current_user),
    db=Depends(get_db),
):
    """实体历史：事实版本、关系投影与调用者自己的记忆。"""
    try:
        return _temporal.get_entity_history(
            db, auth["tenant"], entity_id, user_id=auth.get("sub"),
            admin=is_admin(db, auth), limit=limit,
        )
    except Exception as error:  # noqa: BLE001
        raise _http(error) from error


@router.get(
    "/api/knowledge-graph/entities/{entity_id}/temporal-diff",
    response_model=TemporalDiffResult,
    response_model_exclude_unset=True,
)
def entity_temporal_diff(
    entity_id: str,
    start_time: datetime = Query(),
    end_time: datetime = Query(),
    auth=Depends(current_user),
    db=Depends(get_db),
):
    """同一认知时点下，两个有效时间点之间的事实差异。"""
    try:
        return _temporal.compare_knowledge_versions(
            db, auth["tenant"], entity_id, start_time, end_time,
            user_id=auth.get("sub"), admin=is_admin(db, auth),
        )
    except Exception as error:  # noqa: BLE001
        raise _http(error) from error
