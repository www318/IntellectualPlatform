"""Feishu identity mapping and chat binding administration."""
from __future__ import annotations

import uuid
from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict

from services.api.database import get_db
from services.api.routers.common import audit, owned_kb, require_admin
from services.api.routers.models import FeishuChatBindingRequest, FeishuUserMappingRequest
from services.api.security import current_user

router = APIRouter()


class FeishuUserMappingView(BaseModel):
    """A Feishu open_id -> IPX user mapping row."""

    model_config = ConfigDict(extra="allow")

    id: Any
    open_id: str
    user_id: Any
    email: str | None = None
    display_name: str | None = None
    default_knowledge_base_id: Any = None
    enabled: bool = True
    created_at: Any = None


class FeishuChatBindingView(BaseModel):
    """A Feishu chat -> knowledge base binding row."""

    model_config = ConfigDict(extra="allow")

    id: Any
    chat_id: str
    knowledge_base_id: Any
    knowledge_base_name: str | None = None
    enabled: bool = True
    created_at: Any = None


@router.get("/api/feishu/user-mappings", response_model=list[FeishuUserMappingView], response_model_exclude_unset=True)
def list_feishu_user_mappings(auth=Depends(current_user), db=Depends(get_db)):
    require_admin(db, auth)
    rows = db.execute("SELECT m.id,m.open_id,m.user_id,u.email,u.display_name,m.default_knowledge_base_id,m.enabled,m.created_at FROM feishu_user_mappings m JOIN users u ON u.id=m.user_id AND u.tenant_id=m.tenant_id WHERE m.tenant_id=? ORDER BY m.created_at DESC", (auth["tenant"],)).fetchall()
    return [dict(row) for row in rows]


@router.post("/api/feishu/user-mappings", status_code=201, response_model=FeishuUserMappingView, response_model_exclude_unset=True)
def upsert_feishu_user_mapping(body: FeishuUserMappingRequest, auth=Depends(current_user), db=Depends(get_db)):
    require_admin(db, auth)
    user = db.execute("SELECT id FROM users WHERE id=? AND tenant_id=?", (body.user_id, auth["tenant"])).fetchone()
    if not user:
        raise HTTPException(404, "User not found in this tenant")
    if body.default_knowledge_base_id:
        owned_kb(db, auth["tenant"], body.default_knowledge_base_id)
    mapping_id = str(uuid.uuid4())
    db.execute("INSERT INTO feishu_user_mappings(id,tenant_id,user_id,open_id,default_knowledge_base_id) VALUES(?,?,?,?,?) ON CONFLICT(tenant_id,open_id) DO UPDATE SET user_id=excluded.user_id,default_knowledge_base_id=excluded.default_knowledge_base_id,enabled=TRUE", (mapping_id, auth["tenant"], body.user_id, body.open_id, body.default_knowledge_base_id))
    row = db.execute("SELECT id FROM feishu_user_mappings WHERE tenant_id=? AND open_id=?", (auth["tenant"], body.open_id)).fetchone()
    audit(db, auth, "feishu.identity.map", "feishu_user_mapping", row["id"], {"open_id": body.open_id, "user_id": body.user_id})
    db.commit()
    return {"id": row["id"], "open_id": body.open_id, "user_id": body.user_id, "default_knowledge_base_id": body.default_knowledge_base_id, "enabled": True}


@router.delete("/api/feishu/user-mappings/{open_id}", status_code=204)
def delete_feishu_user_mapping(open_id: str, auth=Depends(current_user), db=Depends(get_db)):
    require_admin(db, auth)
    row = db.execute("SELECT id FROM feishu_user_mappings WHERE tenant_id=? AND open_id=?", (auth["tenant"], open_id)).fetchone()
    if not row:
        raise HTTPException(404, "Mapping not found")
    db.execute("DELETE FROM feishu_user_mappings WHERE id=?", (row["id"],))
    audit(db, auth, "feishu.identity.unmap", "feishu_user_mapping", row["id"], {"open_id": open_id})
    db.commit()


@router.get("/api/feishu/chat-bindings", response_model=list[FeishuChatBindingView], response_model_exclude_unset=True)
def list_feishu_chat_bindings(auth=Depends(current_user), db=Depends(get_db)):
    require_admin(db, auth)
    rows = db.execute("SELECT c.id,c.chat_id,c.knowledge_base_id,k.name AS knowledge_base_name,c.enabled,c.created_at FROM feishu_chat_bindings c JOIN knowledge_bases k ON k.id=c.knowledge_base_id AND k.tenant_id=c.tenant_id WHERE c.tenant_id=? ORDER BY c.created_at DESC", (auth["tenant"],)).fetchall()
    return [dict(row) for row in rows]


@router.post("/api/feishu/chat-bindings", status_code=201, response_model=FeishuChatBindingView, response_model_exclude_unset=True)
def upsert_feishu_chat_binding(body: FeishuChatBindingRequest, auth=Depends(current_user), db=Depends(get_db)):
    require_admin(db, auth)
    owned_kb(db, auth["tenant"], body.knowledge_base_id)
    binding_id = str(uuid.uuid4())
    db.execute("INSERT INTO feishu_chat_bindings(id,tenant_id,chat_id,knowledge_base_id,enabled) VALUES(?,?,?,?,?) ON CONFLICT(tenant_id,chat_id) DO UPDATE SET knowledge_base_id=excluded.knowledge_base_id,enabled=excluded.enabled", (binding_id, auth["tenant"], body.chat_id, body.knowledge_base_id, body.enabled))
    row = db.execute("SELECT id FROM feishu_chat_bindings WHERE tenant_id=? AND chat_id=?", (auth["tenant"], body.chat_id)).fetchone()
    audit(db, auth, "feishu.chat.bind", "feishu_chat_binding", row["id"], {"chat_id": body.chat_id, "knowledge_base_id": body.knowledge_base_id, "enabled": body.enabled})
    db.commit()
    return {"id": row["id"], "chat_id": body.chat_id, "knowledge_base_id": body.knowledge_base_id, "enabled": body.enabled}


@router.delete("/api/feishu/chat-bindings/{chat_id}", status_code=204)
def delete_feishu_chat_binding(chat_id: str, auth=Depends(current_user), db=Depends(get_db)):
    require_admin(db, auth)
    row = db.execute("SELECT id FROM feishu_chat_bindings WHERE tenant_id=? AND chat_id=?", (auth["tenant"], chat_id)).fetchone()
    if not row:
        raise HTTPException(404, "Binding not found")
    db.execute("DELETE FROM feishu_chat_bindings WHERE id=?", (row["id"],))
    audit(db, auth, "feishu.chat.unbind", "feishu_chat_binding", row["id"], {"chat_id": chat_id})
    db.commit()
