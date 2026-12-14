"""租户级资源模板：快速套用 metadata / 配置结构。

模板本身只是 JSON 定义（definition），具体含义由前端消费——知识文档模板
填 metadata、Agent 模板填能力/权限、工作流模板填节点草稿。后端只做存取，
保持与 harness/skill 一致的租户隔离与审计。
"""
from __future__ import annotations

import json
import uuid
from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict

from services.api.database import get_db, is_integrity_error
from services.api.routers.common import audit, require_admin
from services.api.routers.models import TemplateRequest
from services.api.security import current_user

router = APIRouter()


class TemplateView(BaseModel):
    """One tenant resource template as built by ``_template(row)``."""

    model_config = ConfigDict(extra="allow")

    id: Any
    name: str
    kind: str
    description: str | None = None
    definition: dict[str, Any] = {}
    created_at: Any = None
    updated_at: Any = None


def _json(value, fallback):
    if value in (None, ""):
        return fallback
    return json.loads(value) if isinstance(value, str) else value


def _template(row) -> dict:
    return {
        "id": row["id"],
        "name": row["name"],
        "kind": row["kind"],
        "description": row["description"],
        "definition": _json(row["definition"], {}),
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
    }


@router.get("/api/templates", response_model=list[TemplateView], response_model_exclude_unset=True)
def list_templates(auth=Depends(current_user), db=Depends(get_db)):
    rows = db.execute(
        "SELECT * FROM templates WHERE tenant_id=? ORDER BY kind, name",
        (auth["tenant"],),
    ).fetchall()
    return [_template(row) for row in rows]


@router.post("/api/templates", status_code=201, response_model=TemplateView, response_model_exclude_unset=True)
def create_template(body: TemplateRequest, auth=Depends(current_user), db=Depends(get_db)):
    require_admin(db, auth)
    template_id = str(uuid.uuid4())
    try:
        db.execute(
            "INSERT INTO templates(id,tenant_id,name,kind,description,definition) "
            "VALUES(?,?,?,?,?,?)",
            (template_id, auth["tenant"], body.name.strip(), body.kind,
             body.description.strip(), body.definition),
        )
    except Exception as error:
        db.rollback()
        if is_integrity_error(error):
            raise HTTPException(409, "A template with this name and kind already exists") from None
        raise
    audit(db, auth, "template.create", "template", template_id, {"name": body.name, "kind": body.kind})
    db.commit()
    row = db.execute(
        "SELECT * FROM templates WHERE id=? AND tenant_id=?",
        (template_id, auth["tenant"]),
    ).fetchone()
    return _template(row)


@router.delete("/api/templates/{template_id}", status_code=204)
def delete_template(template_id: str, auth=Depends(current_user), db=Depends(get_db)):
    require_admin(db, auth)
    result = db.execute(
        "DELETE FROM templates WHERE id=? AND tenant_id=?",
        (template_id, auth["tenant"]),
    )
    if result.rowcount == 0:
        raise HTTPException(404, "Template not found")
    audit(db, auth, "template.delete", "template", template_id, {})
    db.commit()
