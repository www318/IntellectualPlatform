"""IPX Context：时序事实与实体查询。"""
from __future__ import annotations

from datetime import UTC, date, datetime, time

from fastapi import APIRouter, Depends, HTTPException, Query

from services.api import context_facts
from services.api.database import get_db
from services.api.routers.common import audit, require_admin
from services.api.routers.models import EntityAliasRequest, EntityMergeRequest
from services.api.security import current_user

router = APIRouter()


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
