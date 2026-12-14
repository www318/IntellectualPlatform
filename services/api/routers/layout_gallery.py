"""布局画廊：租户内共享的整窗布局。

一份布局就是 LayoutDocument v1（schemaVersion / center.tabs / right / bottom），
只描述 UI 组合，不携带业务 id。后端负责结构校验与租户隔离，前端负责把它应用
到工作空间。与 templates 一致：读操作按 tenant_id 过滤，写操作记审计。
"""
from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, ConfigDict

from services.api.database import get_db
from services.api.routers.common import audit, is_admin
from services.api.routers.models import LayoutGalleryPublishRequest
from services.api.security import current_user

router = APIRouter()


# --- response models -------------------------------------------------------
# Handlers return plain dicts, which FastAPI would publish as an empty 2xx
# schema. These models mirror ``_item(row, user_id)`` and the normalized
# LayoutDocument v1; ``extra="allow"`` + ``response_model_exclude_unset=True``
# keeps the JSON wire format unchanged. The 204 delete stays unmodelled.


class LayoutTab(BaseModel):
    """One normalized ``center.tabs`` entry."""

    model_config = ConfigDict(extra="allow")

    id: str
    panel: str
    title: str | None = None


class LayoutCenter(BaseModel):
    model_config = ConfigDict(extra="allow")

    tabs: list[LayoutTab]
    activeTabId: str


class LayoutRight(BaseModel):
    model_config = ConfigDict(extra="allow")

    inspectorVisible: bool | None = None


class LayoutBottom(BaseModel):
    model_config = ConfigDict(extra="allow")

    terminalOpen: bool


class LayoutDocument(BaseModel):
    """Normalized LayoutDocument v1 as stored by ``_normalize_document``."""

    model_config = ConfigDict(extra="allow")

    schemaVersion: int
    presetId: str
    center: LayoutCenter
    right: LayoutRight
    bottom: LayoutBottom
    updatedAt: str


class LayoutGalleryItem(BaseModel):
    """One gallery row as built by ``_item(row, user_id)``."""

    model_config = ConfigDict(extra="allow")

    id: str
    name: str
    summary: str
    document: LayoutDocument
    owner_id: str | None = None
    owner_name: str
    star_count: int
    install_count: int
    starred: bool
    owned: bool
    created_at: Any = None
    updated_at: Any = None


class LayoutGalleryList(BaseModel):
    """``GET /api/layout-gallery``: page of items plus the filtered total."""

    model_config = ConfigDict(extra="allow")

    items: list[LayoutGalleryItem]
    total: int


class LayoutStarResult(BaseModel):
    """``POST`` / ``DELETE /api/layout-gallery/{id}/star``."""

    model_config = ConfigDict(extra="allow")

    starred: bool
    star_count: int


class LayoutInstallResult(BaseModel):
    """``POST /api/layout-gallery/{id}/install``."""

    model_config = ConfigDict(extra="allow")

    install_count: int


#: 与桌面端 ViewName 对齐：只接受有实际面板、可通过 hash 路由的视图。
LAYOUT_VIEWS = frozenset({
    "workspace", "tasks", "agent-board", "agent-timeline", "inbox", "teams",
    "models", "agents", "knowledge", "more", "harnesses", "mcp", "skills",
    "web-guidance", "workflows", "devices", "approvals", "monitor", "projects",
    "artifacts", "collaborations", "activity", "memory", "graph", "datasources",
    "intelligence", "agent-workspaces", "automations", "costs", "evaluations",
    "experiments", "a2a", "integrations", "settings", "policies", "audit",
    "templates", "plugins",
})

LAYOUT_PRESETS = frozenset({
    "developer", "control", "knowledge", "team", "review", "focus",
    "triage", "delivery", "operations", "platform",
})

MAX_LAYOUT_TABS = 8


def _document(value) -> dict:
    if isinstance(value, dict):
        return value
    if isinstance(value, str) and value:
        import json

        return json.loads(value)
    return {}


def _normalize_document(value: dict) -> dict:
    """校验并归一化 LayoutDocument v1；结构不合法时返回 422。"""

    def invalid(reason: str) -> HTTPException:
        return HTTPException(422, f"布局文档不合法：{reason}")

    if value.get("schemaVersion") != 1:
        raise invalid("schemaVersion 必须为 1")

    center = value.get("center")
    if not isinstance(center, dict):
        raise invalid("缺少 center")
    raw_tabs = center.get("tabs")
    if not isinstance(raw_tabs, list) or not 1 <= len(raw_tabs) <= MAX_LAYOUT_TABS:
        raise invalid(f"center.tabs 需要 1..{MAX_LAYOUT_TABS} 项")

    tabs: list[dict] = []
    seen: set[str] = set()
    for raw in raw_tabs:
        if not isinstance(raw, dict):
            raise invalid("Tab 必须是对象")
        panel = raw.get("panel")
        if not isinstance(panel, str) or panel not in LAYOUT_VIEWS:
            raise invalid(f"未知视图 {panel!r}")
        if panel in seen:
            raise invalid(f"视图 {panel} 重复")
        seen.add(panel)
        tab = {"id": panel, "panel": panel}
        title = raw.get("title")
        if isinstance(title, str) and title.strip():
            tab["title"] = title.strip()[:40]
        tabs.append(tab)

    active = center.get("activeTabId")
    if not isinstance(active, str) or active not in seen:
        active = tabs[0]["id"]

    right = value.get("right") if isinstance(value.get("right"), dict) else {}
    inspector = right.get("inspectorVisible")
    if inspector is not None and not isinstance(inspector, bool):
        raise invalid("right.inspectorVisible 必须是布尔值或 null")

    bottom = value.get("bottom") if isinstance(value.get("bottom"), dict) else {}
    terminal = bottom.get("terminalOpen", False)
    if not isinstance(terminal, bool):
        raise invalid("bottom.terminalOpen 必须是布尔值")

    preset = value.get("presetId")
    return {
        "schemaVersion": 1,
        "presetId": preset if isinstance(preset, str) and preset in LAYOUT_PRESETS else "custom",
        "center": {"tabs": tabs, "activeTabId": active},
        "right": {"inspectorVisible": inspector},
        "bottom": {"terminalOpen": terminal},
        "updatedAt": datetime.now(UTC).isoformat().replace("+00:00", "Z"),
    }


def _layout_id(value: str) -> str:
    try:
        return str(uuid.UUID(str(value)))
    except (ValueError, AttributeError):
        raise HTTPException(404, "Layout not found") from None


def _item(row, user_id: str) -> dict:
    return {
        "id": row["id"],
        "name": row["name"],
        "summary": row["summary"],
        "document": _document(row["document"]),
        "owner_id": row["owner_id"],
        "owner_name": row["owner_name"] or "未知成员",
        "star_count": row["star_count"],
        "install_count": row["install_count"],
        "starred": bool(row["starred"]),
        "owned": row["owner_id"] == user_id,
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
    }


def _select_layout(db, tenant_id: str, user_id: str, layout_id: str):
    return db.execute(
        "SELECT g.id,g.name,g.summary,g.document,g.owner_id,g.star_count,g.install_count,"
        "g.created_at,g.updated_at,u.display_name AS owner_name,"
        "(s.user_id IS NOT NULL) AS starred "
        "FROM layout_gallery g "
        "LEFT JOIN users u ON u.id=g.owner_id "
        "LEFT JOIN layout_gallery_stars s "
        "ON s.tenant_id=g.tenant_id AND s.layout_id=g.id AND s.user_id=? "
        "WHERE g.tenant_id=? AND g.id=?",
        (user_id, tenant_id, layout_id),
    ).fetchone()


@router.get(
    "/api/layout-gallery",
    response_model=LayoutGalleryList, response_model_exclude_unset=True,
)
def list_layouts(
    query: str = Query(default="", max_length=80),
    sort: str = Query(default="popular", pattern="^(popular|new)$"),
    limit: int = Query(default=24, ge=1, le=60),
    offset: int = Query(default=0, ge=0),
    auth=Depends(current_user),
    db=Depends(get_db),
):
    tenant_id, user_id = auth["tenant"], auth["sub"]
    where = ["g.tenant_id=?"]
    params: list = [tenant_id]
    keyword = query.strip()
    if keyword:
        escaped = keyword.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
        where.append("(g.name ILIKE ? ESCAPE '\\' OR g.summary ILIKE ? ESCAPE '\\')")
        params.extend([f"%{escaped}%", f"%{escaped}%"])

    clause = " AND ".join(where)
    order = (
        "g.created_at DESC"
        if sort == "new"
        else "g.install_count DESC, g.star_count DESC, g.created_at DESC"
    )
    rows = db.execute(
        "SELECT g.id,g.name,g.summary,g.document,g.owner_id,g.star_count,g.install_count,"
        "g.created_at,g.updated_at,u.display_name AS owner_name,"
        "(s.user_id IS NOT NULL) AS starred "
        "FROM layout_gallery g "
        "LEFT JOIN users u ON u.id=g.owner_id "
        "LEFT JOIN layout_gallery_stars s "
        "ON s.tenant_id=g.tenant_id AND s.layout_id=g.id AND s.user_id=? "
        f"WHERE {clause} ORDER BY {order} LIMIT ? OFFSET ?",
        (user_id, *params, limit, offset),
    ).fetchall()
    total = db.execute(
        f"SELECT count(*) AS total FROM layout_gallery g WHERE {clause}", tuple(params),
    ).fetchone()["total"]
    return {"items": [_item(row, user_id) for row in rows], "total": total}


@router.get(
    "/api/layout-gallery/{layout_id}",
    response_model=LayoutGalleryItem, response_model_exclude_unset=True,
)
def get_layout(layout_id: str, auth=Depends(current_user), db=Depends(get_db)):
    row = _select_layout(db, auth["tenant"], auth["sub"], _layout_id(layout_id))
    if not row:
        raise HTTPException(404, "Layout not found")
    return _item(row, auth["sub"])


@router.post(
    "/api/layout-gallery", status_code=201,
    response_model=LayoutGalleryItem, response_model_exclude_unset=True,
)
def publish_layout(
    body: LayoutGalleryPublishRequest,
    auth=Depends(current_user),
    db=Depends(get_db),
):
    name = body.name.strip()
    if not name:
        raise HTTPException(422, "布局名称不能为空")
    document = _normalize_document(body.document)
    layout_id = str(uuid.uuid4())
    db.execute(
        "INSERT INTO layout_gallery(id,tenant_id,owner_id,name,summary,document) "
        "VALUES(?,?,?,?,?,?)",
        (layout_id, auth["tenant"], auth["sub"], name, body.summary.strip(), document),
    )
    audit(db, auth, "layout_gallery.publish", "layout_gallery", layout_id, {"name": name})
    db.commit()
    row = _select_layout(db, auth["tenant"], auth["sub"], layout_id)
    return _item(row, auth["sub"])


def _star_count(db, tenant_id: str, layout_id: str) -> int:
    return db.execute(
        "SELECT count(*) AS total FROM layout_gallery_stars WHERE tenant_id=? AND layout_id=?",
        (tenant_id, layout_id),
    ).fetchone()["total"]


@router.post(
    "/api/layout-gallery/{layout_id}/star",
    response_model=LayoutStarResult, response_model_exclude_unset=True,
)
def star_layout(layout_id: str, auth=Depends(current_user), db=Depends(get_db)):
    layout_id = _layout_id(layout_id)
    if not _select_layout(db, auth["tenant"], auth["sub"], layout_id):
        raise HTTPException(404, "Layout not found")
    db.execute(
        "INSERT INTO layout_gallery_stars(tenant_id,layout_id,user_id) VALUES(?,?,?) "
        "ON CONFLICT DO NOTHING",
        (auth["tenant"], layout_id, auth["sub"]),
    )
    count = _star_count(db, auth["tenant"], layout_id)
    db.execute(
        "UPDATE layout_gallery SET star_count=? WHERE tenant_id=? AND id=?",
        (count, auth["tenant"], layout_id),
    )
    audit(db, auth, "layout_gallery.star", "layout_gallery", layout_id, {"starred": True})
    db.commit()
    return {"starred": True, "star_count": count}


@router.delete(
    "/api/layout-gallery/{layout_id}/star",
    response_model=LayoutStarResult, response_model_exclude_unset=True,
)
def unstar_layout(layout_id: str, auth=Depends(current_user), db=Depends(get_db)):
    layout_id = _layout_id(layout_id)
    if not _select_layout(db, auth["tenant"], auth["sub"], layout_id):
        raise HTTPException(404, "Layout not found")
    db.execute(
        "DELETE FROM layout_gallery_stars WHERE tenant_id=? AND layout_id=? AND user_id=?",
        (auth["tenant"], layout_id, auth["sub"]),
    )
    count = _star_count(db, auth["tenant"], layout_id)
    db.execute(
        "UPDATE layout_gallery SET star_count=? WHERE tenant_id=? AND id=?",
        (count, auth["tenant"], layout_id),
    )
    audit(db, auth, "layout_gallery.unstar", "layout_gallery", layout_id, {"starred": False})
    db.commit()
    return {"starred": False, "star_count": count}


@router.post(
    "/api/layout-gallery/{layout_id}/install",
    response_model=LayoutInstallResult, response_model_exclude_unset=True,
)
def install_layout(layout_id: str, auth=Depends(current_user), db=Depends(get_db)):
    layout_id = _layout_id(layout_id)
    updated = db.execute(
        "UPDATE layout_gallery SET install_count=install_count+1 "
        "WHERE tenant_id=? AND id=? RETURNING install_count",
        (auth["tenant"], layout_id),
    ).fetchone()
    if not updated:
        raise HTTPException(404, "Layout not found")
    audit(db, auth, "layout_gallery.install", "layout_gallery", layout_id,
          {"install_count": updated["install_count"]})
    db.commit()
    return {"install_count": updated["install_count"]}


@router.delete("/api/layout-gallery/{layout_id}", status_code=204)
def delete_layout(layout_id: str, auth=Depends(current_user), db=Depends(get_db)):
    layout_id = _layout_id(layout_id)
    row = _select_layout(db, auth["tenant"], auth["sub"], layout_id)
    if not row:
        raise HTTPException(404, "Layout not found")
    if row["owner_id"] != auth["sub"] and not is_admin(db, auth):
        raise HTTPException(403, "Only the owner or a tenant administrator can delete this layout")
    db.execute("DELETE FROM layout_gallery WHERE tenant_id=? AND id=?", (auth["tenant"], layout_id))
    audit(db, auth, "layout_gallery.delete", "layout_gallery", layout_id, {"name": row["name"]})
    db.commit()
