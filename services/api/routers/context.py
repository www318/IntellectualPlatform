"""IPX Context：时序事实与实体查询。"""
from __future__ import annotations

from datetime import UTC, date, datetime, time

from fastapi import APIRouter, Depends, Query

from services.api import context_facts
from services.api.database import get_db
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
        "SELECT id,name,entity_type FROM entities WHERE tenant_id=? AND name ILIKE ? "
        "ORDER BY name LIMIT ?",
        (auth["tenant"], f"%{q}%", limit),
    ).fetchall()
    return [{"id": str(row["id"]), "name": row["name"], "type": row["entity_type"]} for row in rows]
