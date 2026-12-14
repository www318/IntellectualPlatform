"""Feishu identity mapping and chat binding administration over HTTP.

All six routes are tenant-admin surfaces: non-admins get 403, other tenants see
404 for rows they do not own, and upserts keep the existing row id.
"""
from __future__ import annotations

import uuid

from testlib import issue_token, register_account


def _headers(account: dict) -> dict:
    return {"Authorization": f"Bearer {account['access_token']}"}


def _add_user(tenant_id: str, *, email: str, display_name: str) -> tuple[str, str]:
    from services.api import database

    db = database.connect(tenant_id)
    try:
        user_id = str(uuid.uuid4())
        db.execute(
            "INSERT INTO users(id,tenant_id,email,display_name,password_hash) VALUES(?,?,?,?,'x')",
            (user_id, tenant_id, email, display_name),
        )
        role = db.execute("SELECT id FROM roles WHERE tenant_id=? AND name='member'", (tenant_id,)).fetchone()
        if role is None:
            role_id = str(uuid.uuid4())
            db.execute("INSERT INTO roles(id,tenant_id,name) VALUES(?,?,'member')", (role_id, tenant_id))
        else:
            role_id = role["id"]
        db.execute("INSERT INTO user_roles(tenant_id,user_id,role_id) VALUES(?,?,?)", (tenant_id, user_id, role_id))
        db.commit()
    finally:
        db.close()
    return user_id, issue_token(user_id, tenant_id, roles=["member"])


def _create_kb(tenant_id: str, *, name: str, created_by: str) -> str:
    from services.api import database

    kb_id = str(uuid.uuid4())
    db = database.connect(tenant_id)
    try:
        db.execute(
            "INSERT INTO knowledge_bases(id,tenant_id,name,created_by) VALUES(?,?,?,?)",
            (kb_id, tenant_id, name, created_by),
        )
        db.commit()
    finally:
        db.close()
    return kb_id


def test_feishu_user_mapping_crud_is_admin_only_and_tenant_scoped():
    from fastapi.testclient import TestClient

    from services.api import database
    from services.api.main import app

    owner = register_account("Feishu Mapping Tenant", "Owner", email="owner-mapping@example.test")
    tenant_id, owner_id = owner["user"]["tenant_id"], owner["user"]["id"]
    member_id, member_token = _add_user(tenant_id, email="member-mapping@example.test", display_name="Mapping Member")
    member = {"access_token": member_token, "user": {"id": member_id, "tenant_id": tenant_id}}
    kb_one = _create_kb(tenant_id, name="Mapping KB One", created_by=owner_id)
    kb_two = _create_kb(tenant_id, name="Mapping KB Two", created_by=owner_id)

    stranger = register_account("Feishu Mapping Stranger", "Stranger", email="owner-mapping-stranger@example.test")
    other_tenant, other_user = stranger["user"]["tenant_id"], stranger["user"]["id"]
    kb_other = _create_kb(other_tenant, name="Other Mapping KB", created_by=other_user)

    with TestClient(app) as client:
        # Unauthenticated and non-admin callers are rejected on every route.
        assert client.get("/api/feishu/user-mappings").status_code == 401
        assert client.post("/api/feishu/user-mappings", json={
            "open_id": "ou_member_1", "user_id": member_id,
        }).status_code == 401
        assert client.delete("/api/feishu/user-mappings/ou_member_1").status_code == 401
        assert client.get("/api/feishu/user-mappings", headers=_headers(member)).status_code == 403
        assert client.post("/api/feishu/user-mappings", headers=_headers(member), json={
            "open_id": "ou_member_1", "user_id": member_id,
        }).status_code == 403
        assert client.delete("/api/feishu/user-mappings/ou_member_1", headers=_headers(member)).status_code == 403
        assert client.get("/api/feishu/user-mappings", headers=_headers(owner)).json() == []

        created = client.post("/api/feishu/user-mappings", headers=_headers(owner), json={
            "open_id": "ou_member_1", "user_id": member_id, "default_knowledge_base_id": kb_one,
        })
        assert created.status_code == 201, created.text
        body = created.json()
        assert set(body) == {
            "id", "open_id", "user_id", "default_knowledge_base_id", "enabled",
        }
        assert body["open_id"] == "ou_member_1"
        assert body["user_id"] == member_id
        assert body["default_knowledge_base_id"] == kb_one
        assert body["enabled"] is True
        mapping_id = body["id"]

        listed = client.get("/api/feishu/user-mappings", headers=_headers(owner))
        assert listed.status_code == 200, listed.text
        rows = listed.json()
        assert len(rows) == 1
        row = rows[0]
        assert row["id"] == mapping_id
        assert row["open_id"] == "ou_member_1"
        assert row["user_id"] == member_id
        assert row["email"] == "member-mapping@example.test"
        assert row["display_name"] == "Mapping Member"
        assert row["default_knowledge_base_id"] == kb_one
        assert row["enabled"] is True
        assert row["created_at"] is not None

        # Upsert on (tenant_id, open_id): same row id, rebound user and default KB.
        upserted = client.post("/api/feishu/user-mappings", headers=_headers(owner), json={
            "open_id": "ou_member_1", "user_id": owner_id,
        })
        assert upserted.status_code == 201, upserted.text
        assert upserted.json()["id"] == mapping_id
        assert upserted.json()["user_id"] == owner_id
        assert upserted.json()["default_knowledge_base_id"] is None
        rows = client.get("/api/feishu/user-mappings", headers=_headers(owner)).json()
        assert len(rows) == 1
        assert rows[0]["email"] == "owner-mapping@example.test"
        assert rows[0]["display_name"] == "Owner"
        assert rows[0]["default_knowledge_base_id"] is None

        # Unknown / other-tenant users and knowledge bases are 404, never bound.
        assert client.post("/api/feishu/user-mappings", headers=_headers(owner), json={
            "open_id": "ou_unknown_user", "user_id": str(uuid.uuid4()),
        }).status_code == 404
        cross_user = client.post("/api/feishu/user-mappings", headers=_headers(owner), json={
            "open_id": "ou_other_user", "user_id": other_user,
        })
        assert cross_user.status_code == 404
        assert cross_user.json()["detail"] == "User not found in this tenant"
        cross_kb = client.post("/api/feishu/user-mappings", headers=_headers(owner), json={
            "open_id": "ou_other_kb", "user_id": member_id, "default_knowledge_base_id": kb_other,
        })
        assert cross_kb.status_code == 404
        assert cross_kb.json()["detail"] == "Knowledge base not found"
        missing_kb = client.post("/api/feishu/user-mappings", headers=_headers(owner), json={
            "open_id": "ou_missing_kb", "user_id": member_id, "default_knowledge_base_id": str(uuid.uuid4()),
        })
        assert missing_kb.status_code == 404
        assert missing_kb.json()["detail"] == "Knowledge base not found"
        assert len(client.get("/api/feishu/user-mappings", headers=_headers(owner)).json()) == 1

        # Validation errors happen before any database write.
        assert client.post("/api/feishu/user-mappings", headers=_headers(owner), json={
            "open_id": "ab", "user_id": member_id,
        }).status_code == 422
        assert client.post("/api/feishu/user-mappings", headers=_headers(owner), json={
            "open_id": "ou_no_user",
        }).status_code == 422

        # Another tenant may map the same open_id; neither list sees the other's row.
        other_created = client.post("/api/feishu/user-mappings", headers=_headers(stranger), json={
            "open_id": "ou_member_1", "user_id": other_user, "default_knowledge_base_id": kb_other,
        })
        assert other_created.status_code == 201, other_created.text
        other_id = other_created.json()["id"]
        assert other_id != mapping_id
        assert [r["id"] for r in client.get("/api/feishu/user-mappings", headers=_headers(stranger)).json()] == [other_id]
        assert [r["id"] for r in client.get("/api/feishu/user-mappings", headers=_headers(owner)).json()] == [mapping_id]

        # Cross-tenant delete: B cannot remove an open_id that only tenant A maps.
        a_only = client.post("/api/feishu/user-mappings", headers=_headers(owner), json={
            "open_id": "ou_only_owner", "user_id": owner_id,
        })
        assert a_only.status_code == 201, a_only.text
        a_only_id = a_only.json()["id"]
        assert {r["id"] for r in client.get("/api/feishu/user-mappings", headers=_headers(owner)).json()} == {
            mapping_id, a_only_id,
        }
        cross = client.delete("/api/feishu/user-mappings/ou_only_owner", headers=_headers(stranger))
        assert cross.status_code == 404
        assert cross.json()["detail"] == "Mapping not found"
        assert {r["id"] for r in client.get("/api/feishu/user-mappings", headers=_headers(owner)).json()} == {
            mapping_id, a_only_id,
        }
        assert client.delete("/api/feishu/user-mappings/ou_only_owner", headers=_headers(owner)).status_code == 204
        assert [r["id"] for r in client.get("/api/feishu/user-mappings", headers=_headers(owner)).json()] == [mapping_id]

        # B deleting its own mapping removes only B's row; A's same-named row stays.
        assert client.delete("/api/feishu/user-mappings/ou_member_1", headers=_headers(stranger)).status_code == 204
        assert client.get("/api/feishu/user-mappings", headers=_headers(stranger)).json() == []
        assert [r["id"] for r in client.get("/api/feishu/user-mappings", headers=_headers(owner)).json()] == [mapping_id]
        assert client.delete("/api/feishu/user-mappings/ou_member_1", headers=_headers(stranger)).status_code == 404

        # Re-creating B's mapping gets a fresh id; A deleting its own row leaves B alone.
        rebind = client.post("/api/feishu/user-mappings", headers=_headers(stranger), json={
            "open_id": "ou_member_1", "user_id": other_user,
        })
        assert rebind.status_code == 201, rebind.text
        rebind_id = rebind.json()["id"]
        assert rebind_id != other_id
        deleted = client.delete("/api/feishu/user-mappings/ou_member_1", headers=_headers(owner))
        assert deleted.status_code == 204, deleted.text
        assert client.get("/api/feishu/user-mappings", headers=_headers(owner)).json() == []
        assert [r["id"] for r in client.get("/api/feishu/user-mappings", headers=_headers(stranger)).json()] == [rebind_id]
        assert client.delete("/api/feishu/user-mappings/ou_member_1", headers=_headers(owner)).status_code == 404
        assert client.delete("/api/feishu/user-mappings/ou_member_1", headers=_headers(stranger)).status_code == 204
        assert client.get("/api/feishu/user-mappings", headers=_headers(stranger)).json() == []

    db = database.connect(tenant_id)
    try:
        actions = [r["action"] for r in db.execute(
            "SELECT action FROM audit_logs WHERE tenant_id=? AND resource_type='feishu_user_mapping'",
            (tenant_id,),
        ).fetchall()]
        assert actions.count("feishu.identity.map") == 3
        assert actions.count("feishu.identity.unmap") == 2
        assert db.execute(
            "SELECT 1 FROM feishu_user_mappings WHERE tenant_id=?", (tenant_id,),
        ).fetchone() is None
    finally:
        db.close()


def test_feishu_chat_binding_crud_is_admin_only_and_tenant_scoped():
    from fastapi.testclient import TestClient

    from services.api import database
    from services.api.main import app

    owner = register_account("Feishu Chat Tenant", "Owner", email="owner-chat@example.test")
    tenant_id, owner_id = owner["user"]["tenant_id"], owner["user"]["id"]
    member_id, member_token = _add_user(tenant_id, email="member-chat@example.test", display_name="Chat Member")
    member = {"access_token": member_token, "user": {"id": member_id, "tenant_id": tenant_id}}
    kb_one = _create_kb(tenant_id, name="Chat KB One", created_by=owner_id)
    kb_two = _create_kb(tenant_id, name="Chat KB Two", created_by=owner_id)

    stranger = register_account("Feishu Chat Stranger", "Stranger", email="owner-chat-stranger@example.test")
    other_tenant, other_user = stranger["user"]["tenant_id"], stranger["user"]["id"]
    kb_other = _create_kb(other_tenant, name="Other Chat KB", created_by=other_user)

    with TestClient(app) as client:
        assert client.get("/api/feishu/chat-bindings").status_code == 401
        assert client.post("/api/feishu/chat-bindings", json={
            "chat_id": "oc_chat_1", "knowledge_base_id": kb_one,
        }).status_code == 401
        assert client.delete("/api/feishu/chat-bindings/oc_chat_1").status_code == 401
        assert client.get("/api/feishu/chat-bindings", headers=_headers(member)).status_code == 403
        assert client.post("/api/feishu/chat-bindings", headers=_headers(member), json={
            "chat_id": "oc_chat_1", "knowledge_base_id": kb_one,
        }).status_code == 403
        assert client.delete("/api/feishu/chat-bindings/oc_chat_1", headers=_headers(member)).status_code == 403
        assert client.get("/api/feishu/chat-bindings", headers=_headers(owner)).json() == []

        created = client.post("/api/feishu/chat-bindings", headers=_headers(owner), json={
            "chat_id": "oc_chat_1", "knowledge_base_id": kb_one,
        })
        assert created.status_code == 201, created.text
        body = created.json()
        assert set(body) == {"id", "chat_id", "knowledge_base_id", "enabled"}
        assert body["chat_id"] == "oc_chat_1"
        assert body["knowledge_base_id"] == kb_one
        assert body["enabled"] is True
        binding_id = body["id"]

        rows = client.get("/api/feishu/chat-bindings", headers=_headers(owner)).json()
        assert len(rows) == 1
        assert rows[0]["id"] == binding_id
        assert rows[0]["chat_id"] == "oc_chat_1"
        assert rows[0]["knowledge_base_id"] == kb_one
        assert rows[0]["knowledge_base_name"] == "Chat KB One"
        assert rows[0]["enabled"] is True
        assert rows[0]["created_at"] is not None

        # Upsert keeps the row id and updates the target KB and enabled flag.
        upserted = client.post("/api/feishu/chat-bindings", headers=_headers(owner), json={
            "chat_id": "oc_chat_1", "knowledge_base_id": kb_two, "enabled": False,
        })
        assert upserted.status_code == 201, upserted.text
        assert upserted.json() == {
            "id": binding_id, "chat_id": "oc_chat_1", "knowledge_base_id": kb_two, "enabled": False,
        }
        rows = client.get("/api/feishu/chat-bindings", headers=_headers(owner)).json()
        assert len(rows) == 1
        assert rows[0]["knowledge_base_id"] == kb_two
        assert rows[0]["knowledge_base_name"] == "Chat KB Two"
        assert rows[0]["enabled"] is False

        missing = client.post("/api/feishu/chat-bindings", headers=_headers(owner), json={
            "chat_id": "oc_missing_kb", "knowledge_base_id": str(uuid.uuid4()),
        })
        assert missing.status_code == 404
        assert missing.json()["detail"] == "Knowledge base not found"
        cross = client.post("/api/feishu/chat-bindings", headers=_headers(owner), json={
            "chat_id": "oc_other_kb", "knowledge_base_id": kb_other,
        })
        assert cross.status_code == 404
        assert cross.json()["detail"] == "Knowledge base not found"
        assert client.post("/api/feishu/chat-bindings", headers=_headers(owner), json={
            "chat_id": "oc_no_kb",
        }).status_code == 422
        assert client.post("/api/feishu/chat-bindings", headers=_headers(owner), json={
            "chat_id": "ab", "knowledge_base_id": kb_one,
        }).status_code == 422
        assert len(client.get("/api/feishu/chat-bindings", headers=_headers(owner)).json()) == 1

        # Another tenant may bind the same chat_id independently.
        other_created = client.post("/api/feishu/chat-bindings", headers=_headers(stranger), json={
            "chat_id": "oc_chat_1", "knowledge_base_id": kb_other,
        })
        assert other_created.status_code == 201, other_created.text
        other_id = other_created.json()["id"]
        assert other_id != binding_id
        assert [r["id"] for r in client.get("/api/feishu/chat-bindings", headers=_headers(stranger)).json()] == [other_id]
        assert [r["id"] for r in client.get("/api/feishu/chat-bindings", headers=_headers(owner)).json()] == [binding_id]

        # Cross-tenant delete: B cannot unbind a chat that only tenant A owns.
        a_only = client.post("/api/feishu/chat-bindings", headers=_headers(owner), json={
            "chat_id": "oc_only_owner", "knowledge_base_id": kb_one,
        })
        assert a_only.status_code == 201, a_only.text
        a_only_id = a_only.json()["id"]
        cross = client.delete("/api/feishu/chat-bindings/oc_only_owner", headers=_headers(stranger))
        assert cross.status_code == 404
        assert cross.json()["detail"] == "Binding not found"
        assert {r["id"] for r in client.get("/api/feishu/chat-bindings", headers=_headers(owner)).json()} == {
            binding_id, a_only_id,
        }
        assert client.delete("/api/feishu/chat-bindings/oc_only_owner", headers=_headers(owner)).status_code == 204

        # A deleting its own binding leaves B's same-named binding untouched.
        deleted = client.delete("/api/feishu/chat-bindings/oc_chat_1", headers=_headers(owner))
        assert deleted.status_code == 204, deleted.text
        assert client.get("/api/feishu/chat-bindings", headers=_headers(owner)).json() == []
        assert [r["id"] for r in client.get("/api/feishu/chat-bindings", headers=_headers(stranger)).json()] == [other_id]
        assert client.delete("/api/feishu/chat-bindings/oc_chat_1", headers=_headers(owner)).status_code == 404
        assert client.delete("/api/feishu/chat-bindings/oc_chat_1", headers=_headers(member)).status_code == 403

        # B removing its own binding empties B only.
        assert client.delete("/api/feishu/chat-bindings/oc_chat_1", headers=_headers(stranger)).status_code == 204
        assert client.get("/api/feishu/chat-bindings", headers=_headers(stranger)).json() == []
        assert client.delete("/api/feishu/chat-bindings/oc_chat_1", headers=_headers(stranger)).status_code == 404

    db = database.connect(tenant_id)
    try:
        actions = [r["action"] for r in db.execute(
            "SELECT action FROM audit_logs WHERE tenant_id=? AND resource_type='feishu_chat_binding'",
            (tenant_id,),
        ).fetchall()]
        assert actions.count("feishu.chat.bind") == 3
        assert actions.count("feishu.chat.unbind") == 2
        assert db.execute("SELECT 1 FROM feishu_chat_bindings WHERE tenant_id=?", (tenant_id,)).fetchone() is None
    finally:
        db.close()
