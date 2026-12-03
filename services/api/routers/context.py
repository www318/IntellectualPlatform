"""IPX Context：时序事实、实体与企业规范的查询与维护。"""
from __future__ import annotations

import uuid
from datetime import UTC, date, datetime, time

from fastapi import APIRouter, Depends, HTTPException, Query

from services.api import context_facts
from services.api.database import get_db
from services.api.routers.common import audit, require_admin
from services.api.routers.models import (
    ContextConventionRequest,
    ContextConventionUpdateRequest,
    EntityAliasRequest,
    EntityMergeRequest,
)
from services.api.security import current_user

router = APIRouter()


@router.get("/api/context/bundle")
def get_context_bundle(
    question: str = Query(default="", max_length=2000),
    agent_id: str | None = Query(default=None, max_length=64),
    model: str | None = Query(default=None, max_length=80),
    auth=Depends(current_user),
    db=Depends(get_db),
):
    """任务开始时的上下文快照：规范、经验、偏好、事实与技能。

    每一类都标注来源，并说明因预算被省略的条数，便于排查「模型为什么没看到
    某条规范」，而不是只能从生成的答案反推。``bill`` 给出按模型估算的
    token 用量与预算，``why`` 给出每条的命中理由。
    """
    from services.context_engine.bundle import build_context

    return build_context(
        db, auth["tenant"], question, auth.get("sub"), agent_id, model=model,
    ).to_dict()


@router.get("/api/context/facts")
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


@router.get("/api/context/entities")
def list_entities(
    q: str = Query(default="", max_length=100),
    limit: int = Query(default=20, ge=1, le=100),
    auth=Depends(current_user),
    db=Depends(get_db),
):
    rows = db.execute(
        "SELECT e.id,e.name,e.entity_type FROM entities e WHERE e.tenant_id=? "
        "AND (e.name ILIKE ? OR EXISTS (SELECT 1 FROM entity_aliases a "
        "WHERE a.tenant_id=e.tenant_id AND a.entity_id=e.id AND a.alias ILIKE ?)) "
        "ORDER BY e.name LIMIT ?",
        (auth["tenant"], f"%{q}%", f"%{q}%", limit),
    ).fetchall()
    ids = [str(row["id"]) for row in rows]
    aliases: dict[str, list[str]] = {}
    if ids:
        placeholders = ",".join("?" for _ in ids)
        for alias_row in db.execute(
            f"SELECT entity_id,alias FROM entity_aliases WHERE tenant_id=? AND entity_id IN ({placeholders}) ORDER BY alias",
            (auth["tenant"], *ids),
        ).fetchall():
            aliases.setdefault(str(alias_row["entity_id"]), []).append(alias_row["alias"])
    return [
        {
            "id": str(row["id"]),
            "name": row["name"],
            "type": row["entity_type"],
            "aliases": aliases.get(str(row["id"]), []),
        }
        for row in rows
    ]


@router.post("/api/context/entities/{entity_id}/aliases", status_code=201)
def add_entity_alias(
    entity_id: str,
    body: EntityAliasRequest,
    auth=Depends(current_user),
    db=Depends(get_db),
):
    """把另一个写法登记为实体的别名，后续抽取会解析到同一节点。"""
    require_admin(db, auth)
    try:
        context_facts.add_alias(db, auth["tenant"], entity_id, body.alias)
    except LookupError as error:
        raise HTTPException(404, str(error)) from error
    except ValueError as error:
        raise HTTPException(409, str(error)) from error
    audit(db, auth, "context.entity.alias", "entity", entity_id, {"alias": body.alias})
    db.commit()
    return {"entity_id": entity_id, "alias": body.alias}


@router.post("/api/context/entities/{entity_id}/merge")
def merge_entity(
    entity_id: str,
    body: EntityMergeRequest,
    auth=Depends(current_user),
    db=Depends(get_db),
):
    """把 source 实体合并进路径中的目标实体，事实与别名一起迁移。"""
    require_admin(db, auth)
    try:
        result = context_facts.merge_entities(db, auth["tenant"], entity_id, body.source_entity_id)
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


@router.get("/api/context/conventions")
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


@router.post("/api/context/conventions", status_code=201)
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


@router.patch("/api/context/conventions/{convention_id}")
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


@router.delete("/api/context/conventions/{convention_id}")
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

