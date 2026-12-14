"""Tenant resource templates over HTTP: list, create and delete.

Templates are JSON definitions scoped to a tenant. Reads are open to any
authenticated member; writes require the tenant admin role and are audited.
"""
from __future__ import annotations

import json
import uuid

from testlib import issue_token, register_account


def _headers(account: dict) -> dict:
    return {"Authorization": f"Bearer {account['access_token']}"}


def _add_member(tenant_id: str, *, email: str, display_name: str) -> tuple[str, str]:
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


def test_template_create_list_and_delete_are_admin_only_and_audited():
    from fastapi.testclient import TestClient

    from services.api import database
    from services.api.main import app

    owner = register_account("Templates Tenant", "Owner", email="owner-templates@example.test")
    tenant_id, owner_id = owner["user"]["tenant_id"], owner["user"]["id"]
    member_id, member_token = _add_member(tenant_id, email="member-templates@example.test", display_name="Template Member")
    member = {"access_token": member_token, "user": {"id": member_id, "tenant_id": tenant_id}}
    stranger = register_account("Templates Stranger", "Stranger", email="owner-templates-stranger@example.test")
    other_tenant, other_user = stranger["user"]["tenant_id"], stranger["user"]["id"]

    with TestClient(app) as client:
        # Authentication and role gates on all three routes.
        assert client.get("/api/templates").status_code == 401
        assert client.post("/api/templates", json={"name": "No Auth"}).status_code == 401
        assert client.delete(f"/api/templates/{uuid.uuid4()}").status_code == 401
        assert client.get("/api/templates", headers=_headers(member)).status_code == 200
        assert client.get("/api/templates", headers=_headers(member)).json() == []
        forbidden_create = client.post("/api/templates", headers=_headers(member), json={"name": "Member Template"})
        assert forbidden_create.status_code == 403
        assert forbidden_create.json()["detail"] == "Tenant administrator role required"
        assert client.delete(f"/api/templates/{uuid.uuid4()}", headers=_headers(member)).status_code == 403
        assert client.get("/api/templates", headers=_headers(owner)).json() == []

        # Create with explicit kind/description/definition: whitespace is trimmed around text fields.
        first = client.post("/api/templates", headers=_headers(owner), json={
            "name": "  Checklist  ",
            "kind": "workflow",
            "description": "  run steps  ",
            "definition": {"steps": ["collect", "review"], "nested": {"retries": 2}},
        })
        assert first.status_code == 201, first.text
        body = first.json()
        assert set(body) == {"id", "name", "kind", "description", "definition", "created_at", "updated_at"}
        assert body["name"] == "Checklist"
        assert body["kind"] == "workflow"
        assert body["description"] == "run steps"
        assert body["definition"] == {"steps": ["collect", "review"], "nested": {"retries": 2}}
        assert body["created_at"] is not None and body["updated_at"] is not None
        checklist_workflow_id = body["id"]

        # Defaults apply when only the name is given.
        defaults = client.post("/api/templates", headers=_headers(owner), json={"name": "Agent Default"})
        assert defaults.status_code == 201, defaults.text
        default_body = defaults.json()
        assert default_body["kind"] == "knowledge"
        assert default_body["description"] == ""
        assert default_body["definition"] == {}
        default_id = default_body["id"]

        # Same name is allowed under a different kind, but not duplicated within a kind.
        same_name_other_kind = client.post("/api/templates", headers=_headers(owner), json={
            "name": "Checklist", "kind": "knowledge", "definition": {"items": []},
        })
        assert same_name_other_kind.status_code == 201, same_name_other_kind.text
        assert same_name_other_kind.json()["kind"] == "knowledge"
        assert same_name_other_kind.json()["definition"] == {"items": []}
        checklist_knowledge_id = same_name_other_kind.json()["id"]
        duplicate = client.post("/api/templates", headers=_headers(owner), json={
            "name": "Checklist", "kind": "workflow", "description": "second",
        })
        assert duplicate.status_code == 409, duplicate.text
        assert duplicate.json()["detail"] == "A template with this name and kind already exists"

        # Request validation.
        for payload in (
            {"name": ""},
            {"name": "x" * 201},
            {"name": "Valid", "kind": "k" * 65},
            {"name": "Valid", "description": "d" * 1001},
            {"name": "Valid", "definition": ["not", "an", "object"]},
            {},
        ):
            rejected = client.post("/api/templates", headers=_headers(owner), json=payload)
            assert rejected.status_code == 422, (payload, rejected.status_code, rejected.text)

        # Listing is ordered by (kind, name) for every authenticated member.
        expected = [
            ("Agent Default", "knowledge", default_id),
            ("Checklist", "knowledge", checklist_knowledge_id),
            ("Checklist", "workflow", checklist_workflow_id),
        ]
        for headers in (_headers(owner), _headers(member)):
            listed = client.get("/api/templates", headers=headers)
            assert listed.status_code == 200, listed.text
            assert [(t["name"], t["kind"], t["id"]) for t in listed.json()] == expected
        listed = client.get("/api/templates", headers=_headers(owner)).json()
        assert listed[0]["definition"] == {} and listed[0]["description"] == ""
        assert listed[2]["definition"] == {"steps": ["collect", "review"], "nested": {"retries": 2}}

        # Another tenant starts empty, may reuse names, and cannot delete our rows.
        assert client.get("/api/templates", headers=_headers(stranger)).json() == []
        # Known quirk: a whitespace-only name passes min_length=1 before strip()
        # and is stored as ""; the truly empty "" is rejected by pydantic above.
        blank = client.post("/api/templates", headers=_headers(stranger), json={"name": "   "})
        assert blank.status_code == 201, blank.text
        assert blank.json()["name"] == ""
        assert blank.json()["kind"] == "knowledge"
        assert blank.json()["description"] == ""
        assert blank.json()["definition"] == {}
        blank_id = blank.json()["id"]
        assert [t["id"] for t in client.get("/api/templates", headers=_headers(stranger)).json()] == [blank_id]
        assert client.delete(f"/api/templates/{blank_id}", headers=_headers(stranger)).status_code == 204
        assert client.get("/api/templates", headers=_headers(stranger)).json() == []

        other = client.post("/api/templates", headers=_headers(stranger), json={
            "name": "Checklist", "kind": "workflow", "definition": {"tenant": "other"},
        })
        assert other.status_code == 201, other.text
        other_id = other.json()["id"]
        assert other_id != checklist_workflow_id
        assert [t["id"] for t in client.get("/api/templates", headers=_headers(stranger)).json()] == [other_id]
        cross_delete = client.delete(f"/api/templates/{other_id}", headers=_headers(owner))
        assert cross_delete.status_code == 404
        assert cross_delete.json()["detail"] == "Template not found"
        assert [t["id"] for t in client.get("/api/templates", headers=_headers(stranger)).json()] == [other_id]
        assert client.delete(f"/api/templates/{checklist_workflow_id}", headers=_headers(stranger)).status_code == 404
        assert len(client.get("/api/templates", headers=_headers(owner)).json()) == 3

        # Delete removes exactly one row; repeating or using an unknown id is 404.
        deleted = client.delete(f"/api/templates/{checklist_workflow_id}", headers=_headers(owner))
        assert deleted.status_code == 204, deleted.text
        assert deleted.content == b""
        remaining = client.get("/api/templates", headers=_headers(owner)).json()
        assert [(t["name"], t["kind"], t["id"]) for t in remaining] == [
            ("Agent Default", "knowledge", default_id),
            ("Checklist", "knowledge", checklist_knowledge_id),
        ]
        assert client.delete(f"/api/templates/{checklist_workflow_id}", headers=_headers(owner)).status_code == 404
        assert client.delete(f"/api/templates/{uuid.uuid4()}", headers=_headers(owner)).status_code == 404
        assert [t["id"] for t in client.get("/api/templates", headers=_headers(stranger)).json()] == [other_id]

        # A member still cannot delete an existing template.
        member_delete = client.delete(f"/api/templates/{default_id}", headers=_headers(member))
        assert member_delete.status_code == 403
        assert len(client.get("/api/templates", headers=_headers(owner)).json()) == 2

        # Deleting the other tenant's template did not leak state across tenants.
        assert client.delete(f"/api/templates/{other_id}", headers=_headers(stranger)).status_code == 204
        assert client.get("/api/templates", headers=_headers(stranger)).json() == []

    db = database.connect(tenant_id)
    try:
        assert db.execute(
            "SELECT 1 FROM templates WHERE tenant_id=? AND id=?", (tenant_id, checklist_workflow_id),
        ).fetchone() is None
        creates = db.execute(
            "SELECT user_id,resource_id,details FROM audit_logs WHERE tenant_id=? AND action='template.create' "
            "ORDER BY created_at, id",
            (tenant_id,),
        ).fetchall()
        assert len(creates) == 3
        assert {r["resource_id"] for r in creates} == {
            checklist_workflow_id, default_id, checklist_knowledge_id,
        }
        assert all(str(r["user_id"]) == owner_id for r in creates)
        first_audit = next(r for r in creates if r["resource_id"] == checklist_workflow_id)
        # Audit keeps the raw (unstripped) request name, while the row stores the trimmed one.
        assert json.loads(first_audit["details"]) == {"name": "  Checklist  ", "kind": "workflow"}
        deletes = db.execute(
            "SELECT user_id,resource_id FROM audit_logs WHERE tenant_id=? AND action='template.delete'",
            (tenant_id,),
        ).fetchall()
        assert [(str(r["user_id"]), r["resource_id"]) for r in deletes] == [(owner_id, checklist_workflow_id)]
        assert db.execute(
            "SELECT resource_type FROM audit_logs WHERE tenant_id=? AND action='template.delete'",
            (tenant_id,),
        ).fetchone()["resource_type"] == "template"
    finally:
        db.close()

    other_db = database.connect(other_tenant)
    try:
        assert other_db.execute(
            "SELECT 1 FROM templates WHERE tenant_id=?", (other_tenant,),
        ).fetchone() is None
        other_creates = other_db.execute(
            "SELECT resource_id FROM audit_logs WHERE tenant_id=? AND action='template.create'", (other_tenant,),
        ).fetchall()
        assert {r["resource_id"] for r in other_creates} == {blank_id, other_id}
        other_deletes = other_db.execute(
            "SELECT resource_id FROM audit_logs WHERE tenant_id=? AND action='template.delete'", (other_tenant,),
        ).fetchall()
        assert {r["resource_id"] for r in other_deletes} == {blank_id, other_id}
        # Owner/member ids used above belong to tenant A only.
        assert other_db.execute(
            "SELECT 1 FROM audit_logs WHERE tenant_id=? AND user_id=?", (other_tenant, owner_id),
        ).fetchone() is None
        assert str(other_user)
    finally:
        other_db.close()
