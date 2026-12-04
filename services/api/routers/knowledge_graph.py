"""知识图谱 HTTP API。

KG-02 的本体管理、KG-03 的实体治理，以及 KG-07 的图谱查询。所有读接口都先
经过 :mod:`services.api.graph_query` / :mod:`services.api.graph_acl` 的对象级
ACL 预过滤，只暴露可见节点、可见边与可见证据。
"""
from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, ConfigDict, Field

from services.api import entity_governance, graph_query, ontology
from services.api.database import get_db, is_integrity_error
from services.api.routers.common import audit, is_admin, require_admin
from services.api.security import current_user

router = APIRouter()


class OntologyCreateRequest(BaseModel):
    model_config = ConfigDict(populate_by_name=True)

    name: str = Field(min_length=1, max_length=120)
    definition: dict[str, Any] = Field(default_factory=dict, alias="schema")
    activate: bool = False
    reason: str = Field(default="", max_length=500)


class OntologyVersionRequest(BaseModel):
    reason: str = Field(default="", max_length=500)


class MergeRequest(BaseModel):
    target_entity_id: str = Field(min_length=8, max_length=64)
    source_entity_id: str = Field(min_length=8, max_length=64)
    reason: str = Field(default="", max_length=500)


class MergeCandidateRefreshRequest(BaseModel):
    limit: int = Field(default=50, ge=1, le=200)


class AliasCreateRequest(BaseModel):
    alias: str = Field(min_length=1, max_length=200)
    source_document_id: str | None = Field(default=None, max_length=64)
    reason: str = Field(default="", max_length=500)


class EvidenceReviewRequest(BaseModel):
    evidence_id: str = Field(min_length=8, max_length=64)
    action: str = Field(pattern="^(approve|retract)$")
    reason: str = Field(default="", max_length=500)


class GovernanceDecisionRequest(BaseModel):
    reason: str = Field(default="", max_length=500)


def _conflict(error: Exception) -> HTTPException:
    return HTTPException(409, "Ontology version conflict; retry the request")


@router.get("/api/knowledge-graph/ontologies")
def list_ontologies(auth=Depends(current_user), db=Depends(get_db)):
    """租户内全部本体的概览：最新版本、激活版本与类型数量。"""
    return {"ontologies": ontology.list_ontologies(db, auth["tenant"])}


@router.post("/api/knowledge-graph/ontologies", status_code=201)
def create_ontology(
    body: OntologyCreateRequest,
    auth=Depends(current_user),
    db=Depends(get_db),
):
    """追加一个本体版本；默认草稿，``activate=true`` 时立即生效。"""
    require_admin(db, auth)
    try:
        created = ontology.create_version(
            db, auth["tenant"], body.name, body.definition,
            created_by=auth.get("sub"), activate=body.activate, reason=body.reason,
        )
    except ValueError as error:
        raise HTTPException(422, str(error)) from error
    except Exception as error:  # noqa: BLE001 - 唯一约束冲突映射为 409
        if is_integrity_error(error):
            db.rollback()
            raise _conflict(error) from error
        raise
    audit(db, auth, "knowledge_graph.ontology.create", "kg_ontology", created["id"], {
        "name": created["name"], "version": created["version"], "status": created["status"],
    })
    db.commit()
    return created


@router.get("/api/knowledge-graph/ontologies/{name}")
def get_ontology(name: str, auth=Depends(current_user), db=Depends(get_db)):
    """某本体的全部版本。"""
    result = ontology.get_ontology(db, auth["tenant"], name)
    if result is None:
        raise HTTPException(404, "Ontology not found")
    return result


@router.get("/api/knowledge-graph/ontologies/{name}/versions/{version}")
def get_ontology_version(
    name: str,
    version: int,
    auth=Depends(current_user),
    db=Depends(get_db),
):
    result = ontology.get_version(db, auth["tenant"], name, version)
    if result is None:
        raise HTTPException(404, "Ontology version not found")
    return result


@router.get("/api/knowledge-graph/ontologies/{name}/diff")
def diff_ontology_versions(
    name: str,
    from_version: int = Query(alias="from", ge=1),
    to_version: int = Query(alias="to", ge=1),
    auth=Depends(current_user),
    db=Depends(get_db),
):
    """两个版本之间的结构差异：类型增删改与属性级变化。"""
    result = ontology.diff_versions(db, auth["tenant"], name, from_version, to_version)
    if result is None:
        raise HTTPException(404, "Ontology version not found")
    return result


@router.post("/api/knowledge-graph/ontologies/{name}/versions/{version}/activate")
def activate_ontology_version(
    name: str,
    version: int,
    body: OntologyVersionRequest,
    auth=Depends(current_user),
    db=Depends(get_db),
):
    """激活一个版本；同名旧激活版本自动退役。"""
    require_admin(db, auth)
    result = ontology.activate_version(
        db, auth["tenant"], name, version, actor_id=auth.get("sub"), reason=body.reason,
    )
    if result is None:
        raise HTTPException(404, "Ontology version not found")
    audit(db, auth, "knowledge_graph.ontology.activate", "kg_ontology", result["id"], {
        "name": name, "version": version,
    })
    db.commit()
    return result


@router.post("/api/knowledge-graph/ontologies/{name}/versions/{version}/retire")
def retire_ontology_version(
    name: str,
    version: int,
    body: OntologyVersionRequest,
    auth=Depends(current_user),
    db=Depends(get_db),
):
    """退役一个版本；退役后该版本不再参与写入校验。"""
    require_admin(db, auth)
    result = ontology.retire_version(
        db, auth["tenant"], name, version, actor_id=auth.get("sub"), reason=body.reason,
    )
    if result is None:
        raise HTTPException(404, "Ontology version not found")
    audit(db, auth, "knowledge_graph.ontology.retire", "kg_ontology", result["id"], {
        "name": name, "version": version,
    })
    db.commit()
    return result


# ---------------------------------------------------------------- 图谱查询
# KG-07：只提供组合过滤，不接受任意 SQL/Cypher。标识符先校验 UUID，非法输入
# 返回 422；不可见对象与不存在对象统一返回 404，不泄露存在性。


def _uuid(value: str, field: str = "id") -> str:
    try:
        return str(uuid.UUID(str(value)))
    except (TypeError, ValueError, AttributeError) as error:
        raise HTTPException(422, f"{field} must be a UUID") from error


def _graph_reader(db, auth) -> bool:
    """图谱管理员：本租户内可见全部节点；普通用户按文档 ACL 过滤。"""
    return is_admin(db, auth)


@router.get("/api/knowledge-graph/overview")
def graph_overview(auth=Depends(current_user), db=Depends(get_db)):
    """可见图谱规模：节点、边、证据来源、构建状态与本体数量。"""
    return graph_query.overview(
        db, auth["tenant"], auth.get("sub"), admin=_graph_reader(db, auth),
    )


@router.get("/api/knowledge-graph/entities")
def list_entities(
    q: str | None = Query(default=None, max_length=200),
    entity_type: list[str] | None = Query(default=None),
    status: str = Query(default="ACTIVE", pattern="^(ACTIVE|MERGED|RETIRED|ALL)$"),
    source_document_id: str | None = Query(default=None),
    knowledge_base_id: str | None = Query(default=None),
    updated_from: datetime | None = Query(default=None),
    updated_to: datetime | None = Query(default=None),
    sort: str = Query(default="name", pattern="^(name|updated_at|created_at)$"),
    order: str = Query(default="asc", pattern="^(asc|desc)$"),
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    auth=Depends(current_user),
    db=Depends(get_db),
):
    """实体搜索：关键词、类型、状态、来源文档、知识库与更新时间过滤。"""
    if entity_type and len(entity_type) > 20:
        raise HTTPException(422, "entity_type accepts at most 20 values")
    return graph_query.list_entities(
        db, auth["tenant"], auth.get("sub"),
        admin=_graph_reader(db, auth),
        query=(q or "").strip() or None,
        entity_types=entity_type or None,
        status=status,
        source_document_id=(
            _uuid(source_document_id, "source_document_id") if source_document_id else None
        ),
        knowledge_base_id=(
            _uuid(knowledge_base_id, "knowledge_base_id") if knowledge_base_id else None
        ),
        updated_from=updated_from,
        updated_to=updated_to,
        sort=sort,
        order=order,
        limit=limit,
        offset=offset,
    )


@router.get("/api/knowledge-graph/entities/{entity_id}")
def get_entity(entity_id: str, auth=Depends(current_user), db=Depends(get_db)):
    """实体详情：属性、可见别名、可见来源与关系数量。"""
    result = graph_query.get_entity(
        db, auth["tenant"], auth.get("sub"), _uuid(entity_id, "entity_id"),
        admin=_graph_reader(db, auth),
    )
    if result is None:
        raise HTTPException(404, "Entity not found")
    return result


@router.get("/api/knowledge-graph/entities/{entity_id}/neighbors")
def list_neighbors(
    entity_id: str,
    direction: str = Query(default="both", pattern="^(both|out|in)$"),
    relation_type: list[str] | None = Query(default=None),
    as_of: datetime | None = Query(default=None),
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    auth=Depends(current_user),
    db=Depends(get_db),
):
    """一跳邻居；``as_of`` 按关系的有效时间窗口过滤。"""
    if relation_type and len(relation_type) > 20:
        raise HTTPException(422, "relation_type accepts at most 20 values")
    result = graph_query.neighbors(
        db, auth["tenant"], auth.get("sub"), _uuid(entity_id, "entity_id"),
        admin=_graph_reader(db, auth),
        direction=direction,
        relation_types=relation_type or None,
        as_of=as_of,
        limit=limit,
        offset=offset,
    )
    if result is None:
        raise HTTPException(404, "Entity not found")
    return result


@router.get("/api/knowledge-graph/relationships")
def list_relationships(
    entity_id: str | None = Query(default=None),
    relation_type: list[str] | None = Query(default=None),
    status: str = Query(default="ACTIVE", pattern="^(ACTIVE|SUPERSEDED|RETRACTED|ALL)$"),
    as_of: datetime | None = Query(default=None),
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    auth=Depends(current_user),
    db=Depends(get_db),
):
    """关系检索：可按实体、类型、状态与有效时间过滤。"""
    if relation_type and len(relation_type) > 20:
        raise HTTPException(422, "relation_type accepts at most 20 values")
    return graph_query.list_relationships(
        db, auth["tenant"], auth.get("sub"),
        admin=_graph_reader(db, auth),
        entity_id=_uuid(entity_id, "entity_id") if entity_id else None,
        relation_types=relation_type or None,
        status=status,
        as_of=as_of,
        limit=limit,
        offset=offset,
    )


@router.get("/api/knowledge-graph/relationships/{relationship_id}")
def get_relationship(
    relationship_id: str,
    auth=Depends(current_user),
    db=Depends(get_db),
):
    """关系详情；证据只包含当前用户可见的来源文档。"""
    result = graph_query.get_relationship(
        db, auth["tenant"], auth.get("sub"), _uuid(relationship_id, "relationship_id"),
        admin=_graph_reader(db, auth),
    )
    if result is None:
        raise HTTPException(404, "Relationship not found")
    return result


@router.get("/api/knowledge-graph/entities/{entity_id}/aliases")
def list_entity_aliases(
    entity_id: str,
    auth=Depends(current_user),
    db=Depends(get_db),
):
    """实体别名与来源文档；属于管理面，仅租户管理员可读。"""
    require_admin(db, auth)
    return {
        "aliases": entity_governance.list_entity_aliases(
            db, auth["tenant"], _uuid(entity_id, "entity_id"),
        )
    }


@router.post("/api/knowledge-graph/entities/{entity_id}/aliases", status_code=201)
def create_entity_alias(
    entity_id: str,
    body: AliasCreateRequest,
    auth=Depends(current_user),
    db=Depends(get_db),
):
    """追加别名；带来源文档时登记证据，普通用户按该文档 ACL 可见。"""
    require_admin(db, auth)
    try:
        result = entity_governance.add_entity_alias(
            db, auth["tenant"], _uuid(entity_id, "entity_id"), body.alias,
            source_document_id=body.source_document_id,
            actor_id=auth.get("sub"), reason=body.reason,
        )
    except (LookupError, ValueError) as error:
        raise _governance_error(error) from error
    audit(db, auth, "knowledge_graph.entity.alias.add", "entity", entity_id, result)
    return result


@router.delete("/api/knowledge-graph/entities/{entity_id}/aliases")
def delete_entity_alias(
    entity_id: str,
    alias: str = Query(min_length=1, max_length=200),
    auth=Depends(current_user),
    db=Depends(get_db),
):
    """移除指向该实体的别名；证据级联删除。"""
    require_admin(db, auth)
    try:
        result = entity_governance.remove_entity_alias(
            db, auth["tenant"], _uuid(entity_id, "entity_id"), alias,
            actor_id=auth.get("sub"),
        )
    except (LookupError, ValueError) as error:
        raise _governance_error(error) from error
    audit(db, auth, "knowledge_graph.entity.alias.remove", "entity", entity_id, result)
    return result


@router.post("/api/knowledge-graph/relationships/{relationship_id}/review")
def review_relationship_evidence(
    relationship_id: str,
    body: EvidenceReviewRequest,
    auth=Depends(current_user),
    db=Depends(get_db),
):
    """审核关系证据：通过恢复 ACTIVE，撤回后重算关系状态并写审计。"""
    require_admin(db, auth)
    try:
        result = entity_governance.review_relation_evidence(
            db, auth["tenant"], _uuid(relationship_id, "relationship_id"),
            _uuid(body.evidence_id, "evidence_id"),
            action=body.action, actor_id=auth.get("sub"), reason=body.reason,
        )
    except (LookupError, ValueError) as error:
        raise _governance_error(error) from error
    audit(db, auth, "knowledge_graph.relationship.evidence.review", "entity_relation",
          relationship_id, result)
    return result


@router.get("/api/knowledge-graph/subgraph")
def get_subgraph(
    center: str = Query(min_length=8, max_length=64),
    depth: int = Query(default=2, ge=1, le=graph_query.MAX_SUBGRAPH_DEPTH),
    node_limit: int = Query(default=100, ge=1, le=graph_query.MAX_SUBGRAPH_NODES),
    edge_limit: int = Query(default=200, ge=1, le=graph_query.MAX_SUBGRAPH_EDGES),
    entity_type: list[str] | None = Query(default=None),
    relation_type: list[str] | None = Query(default=None),
    as_of: datetime | None = Query(default=None),
    timeout_ms: int = Query(default=graph_query.DEFAULT_TIMEOUT_MS, ge=100, le=5000),
    auth=Depends(current_user),
    db=Depends(get_db),
):
    """以中心实体为起点的受限子图，逐层 ACL 过滤并带查询预算。"""
    result = graph_query.subgraph(
        db, auth["tenant"], auth.get("sub"), _uuid(center, "center"),
        admin=_graph_reader(db, auth),
        depth=depth,
        node_limit=node_limit,
        edge_limit=edge_limit,
        entity_types=entity_type or None,
        relation_types=relation_type or None,
        as_of=as_of,
        timeout_ms=timeout_ms,
    )
    if result is None:
        raise HTTPException(404, "Entity not found")
    return result


@router.get("/api/knowledge-graph/paths")
def find_paths(
    from_entity: str = Query(alias="from", min_length=8, max_length=64),
    to_entity: str = Query(alias="to", min_length=8, max_length=64),
    max_depth: int = Query(default=4, ge=1, le=graph_query.MAX_PATH_DEPTH),
    max_paths: int = Query(default=5, ge=1, le=graph_query.MAX_PATHS),
    relation_type: list[str] | None = Query(default=None),
    timeout_ms: int = Query(default=graph_query.DEFAULT_TIMEOUT_MS, ge=100, le=5000),
    auth=Depends(current_user),
    db=Depends(get_db),
):
    """受限多跳路径：去环、最大深度、最大路径数与超时。"""
    result = graph_query.paths(
        db, auth["tenant"], auth.get("sub"),
        _uuid(from_entity, "from"), _uuid(to_entity, "to"),
        admin=_graph_reader(db, auth),
        max_depth=max_depth,
        max_paths=max_paths,
        relation_types=relation_type or None,
        timeout_ms=timeout_ms,
    )
    if result is None:
        raise HTTPException(404, "Entity not found")
    return result


@router.get("/api/knowledge-graph/evidence/{evidence_id}")
def get_evidence(evidence_id: str, auth=Depends(current_user), db=Depends(get_db)):
    """证据详情；来源文档不可见时返回 404。"""
    result = graph_query.get_evidence(
        db, auth["tenant"], auth.get("sub"), _uuid(evidence_id, "evidence_id"),
        admin=_graph_reader(db, auth),
    )
    if result is None:
        raise HTTPException(404, "Evidence not found")
    return result


@router.get("/api/knowledge-graph/builds")
def list_builds(
    status: str = Query(
        default="ALL", pattern="^(PENDING|RUNNING|COMPLETED|FAILED|ALL)$",
    ),
    document_id: str | None = Query(default=None),
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    auth=Depends(current_user),
    db=Depends(get_db),
):
    """构建任务列表；属于管理面，仅租户管理员可读。"""
    require_admin(db, auth)
    return graph_query.list_builds(
        db, auth["tenant"],
        status=status,
        document_id=_uuid(document_id, "document_id") if document_id else None,
        limit=limit,
        offset=offset,
    )


@router.get("/api/knowledge-graph/builds/{build_id}")
def get_build(build_id: str, auth=Depends(current_user), db=Depends(get_db)):
    require_admin(db, auth)
    result = graph_query.get_build(db, auth["tenant"], _uuid(build_id, "build_id"))
    if result is None:
        raise HTTPException(404, "Build job not found")
    return result


@router.get("/api/knowledge-graph/audit")
def list_audit(
    action: str | None = Query(default=None, max_length=64),
    target_type: str | None = Query(default=None, max_length=32),
    target_id: str | None = Query(default=None),
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    auth=Depends(current_user),
    db=Depends(get_db),
):
    """图谱治理审计；仅租户管理员可读。"""
    require_admin(db, auth)
    return graph_query.list_audit(
        db, auth["tenant"],
        action=action,
        target_type=target_type,
        target_id=_uuid(target_id, "target_id") if target_id else None,
        limit=limit,
        offset=offset,
    )


# ---------------------------------------------------------------- 实体治理


def _governance_error(error: Exception) -> HTTPException:
    if isinstance(error, LookupError):
        return HTTPException(404, str(error))
    message = str(error)
    return HTTPException(409 if ("already" in message or "currently" in message) else 422, message)


@router.get("/api/knowledge-graph/governance/merge-candidates")
def list_merge_candidates(
    status: str = Query(default="PENDING", pattern="^(PENDING|APPROVED|REJECTED|ALL)$"),
    limit: int = Query(default=50, ge=1, le=200),
    auth=Depends(current_user),
    db=Depends(get_db),
):
    """待审合并候选；``status=ALL`` 返回全部历史决策。"""
    require_admin(db, auth)
    return {
        "candidates": entity_governance.list_merge_candidates(
            db, auth["tenant"], status="" if status == "ALL" else status, limit=limit,
        )
    }


@router.post("/api/knowledge-graph/governance/merge-candidates/refresh")
def refresh_merge_candidates(
    body: MergeCandidateRefreshRequest,
    auth=Depends(current_user),
    db=Depends(get_db),
):
    """按规范化包含关系重新生成候选；已拒绝的候选不会自动恢复为待审。"""
    require_admin(db, auth)
    candidates = entity_governance.refresh_merge_candidates(
        db, auth["tenant"], limit=body.limit, created_by=auth.get("sub"),
    )
    audit(db, auth, "knowledge_graph.merge_candidates.refresh", "tenant", auth["tenant"], {
        "pending": len(candidates),
    })
    return {"candidates": candidates}


@router.post("/api/knowledge-graph/governance/merge-candidates/{candidate_id}/approve")
def approve_merge_candidate(
    candidate_id: str,
    body: GovernanceDecisionRequest,
    auth=Depends(current_user),
    db=Depends(get_db),
):
    require_admin(db, auth)
    try:
        result = entity_governance.decide_merge_candidate(
            db, auth["tenant"], candidate_id,
            approve=True, actor_id=auth.get("sub"), reason=body.reason,
        )
    except (LookupError, ValueError) as error:
        raise _governance_error(error) from error
    audit(db, auth, "knowledge_graph.merge_candidate.approve", "kg_entity_merge_candidate",
          candidate_id, result)
    return result


@router.post("/api/knowledge-graph/governance/merge-candidates/{candidate_id}/reject")
def reject_merge_candidate(
    candidate_id: str,
    body: GovernanceDecisionRequest,
    auth=Depends(current_user),
    db=Depends(get_db),
):
    require_admin(db, auth)
    try:
        result = entity_governance.decide_merge_candidate(
            db, auth["tenant"], candidate_id,
            approve=False, actor_id=auth.get("sub"), reason=body.reason,
        )
    except (LookupError, ValueError) as error:
        raise _governance_error(error) from error
    audit(db, auth, "knowledge_graph.merge_candidate.reject", "kg_entity_merge_candidate",
          candidate_id, result)
    return result


@router.post("/api/knowledge-graph/governance/merges", status_code=201)
def create_merge(
    body: MergeRequest,
    auth=Depends(current_user),
    db=Depends(get_db),
):
    """直接执行一次软合并，写合并事件与治理审计。"""
    require_admin(db, auth)
    try:
        result = entity_governance.merge_entities(
            db, auth["tenant"], body.target_entity_id, body.source_entity_id,
            actor_id=auth.get("sub"), reason=body.reason,
        )
    except (LookupError, ValueError) as error:
        raise _governance_error(error) from error
    audit(db, auth, "knowledge_graph.entity.merge", "entity", body.target_entity_id, result)
    return result


@router.get("/api/knowledge-graph/governance/merges")
def list_merge_events(
    source_entity_id: str | None = Query(default=None, max_length=64),
    limit: int = Query(default=50, ge=1, le=200),
    auth=Depends(current_user),
    db=Depends(get_db),
):
    """合并与撤销事件时间线，也是撤销操作的入口。"""
    require_admin(db, auth)
    try:
        events = entity_governance.list_merge_events(
            db, auth["tenant"], source_entity_id=source_entity_id, limit=limit,
        )
    except ValueError as error:
        raise HTTPException(422, str(error)) from error
    return {"events": events}


@router.post("/api/knowledge-graph/governance/merges/{merge_event_id}/undo")
def undo_merge(
    merge_event_id: str,
    body: GovernanceDecisionRequest,
    auth=Depends(current_user),
    db=Depends(get_db),
):
    """按合并事件快照撤销合并。"""
    require_admin(db, auth)
    try:
        result = entity_governance.undo_merge(
            db, auth["tenant"], merge_event_id,
            actor_id=auth.get("sub"), reason=body.reason,
        )
    except (LookupError, ValueError) as error:
        raise _governance_error(error) from error
    audit(db, auth, "knowledge_graph.entity.merge.undo", "entity",
          result["source_entity_id"], result)
    return result
