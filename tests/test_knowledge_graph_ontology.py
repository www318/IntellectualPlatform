"""KG-02 本体管理：schema 校验、版本生命周期与差异。"""
from __future__ import annotations

import uuid

import pytest

from conftest import register_account
from services.api import database, ontology

SCHEMA_V1 = {
    "entity_types": {
        "PERSON": {
            "label": "人员",
            "attributes": {"title": {"type": "string"}},
        },
        "TEAM": {"label": "团队"},
    },
    "relation_types": {
        "REPORTS_TO": {"source_types": ["PERSON"], "target_types": ["PERSON"]},
    },
}

SCHEMA_V2 = {
    "entity_types": {
        "PERSON": {
            "label": "人员",
            "attributes": {
                "title": {"type": "string"},
                "email": {"type": "string", "required": True},
            },
        },
        "TEAM": {"label": "团队"},
        "EQUIPMENT": {"label": "设备"},
    },
    "relation_types": {
        "REPORTS_TO": {"source_types": ["PERSON"], "target_types": ["PERSON"]},
        "OWNS": {"source_types": ["TEAM"], "target_types": ["EQUIPMENT"]},
    },
}


def test_validate_schema_normalizes_defaults_and_rejects_invalid_shapes():
    normalized = ontology.validate_schema(
        {"entity_types": {"PERSON": {"attributes": {"title": {}}}}}
    )
    assert normalized["entity_types"]["PERSON"]["attributes"]["title"] == {
        "type": "string", "required": False,
    }

    with pytest.raises(ValueError):
        ontology.validate_schema({"entity_types": []})
    with pytest.raises(ValueError):
        ontology.validate_schema({"unknown_section": {}})
    with pytest.raises(ValueError):
        ontology.validate_schema(
            {"entity_types": {"PERSON": {"attributes": {"title": {"type": "xml"}}}}}
        )
    with pytest.raises(ValueError):
        ontology.validate_schema(
            {"entity_types": {"PERSON": {}},
             "relation_types": {"OWNS": {"source_types": ["MISSING"]}}}
        )


def test_diff_schemas_reports_types_and_attributes():
    delta = ontology.diff_schemas(SCHEMA_V1, SCHEMA_V2)
    assert delta["entity_types"]["added"] == ["EQUIPMENT"]
    assert delta["relation_types"]["added"] == ["OWNS"]
    assert delta["attributes"]["entity_types.PERSON"]["added"] == ["email"]


def _headers(account: dict) -> dict:
    return {"Authorization": f"Bearer {account['access_token']}"}


def _client():
    from fastapi.testclient import TestClient

    from services.api.main import app

    return TestClient(app)


def test_ontology_version_lifecycle_and_audit():
    account = register_account("Ontology Lifecycle Tenant")
    tenant_id = account["user"]["tenant_id"]
    headers = _headers(account)

    with _client() as client:
        first = client.post(
            "/api/knowledge-graph/ontologies",
            headers=headers,
            json={"name": "ipx-core", "schema": SCHEMA_V1, "activate": True},
        )
        assert first.status_code == 201, first.text
        assert first.json()["version"] == 1
        assert first.json()["status"] == "ACTIVE"

        second = client.post(
            "/api/knowledge-graph/ontologies",
            headers=headers,
            json={"name": "ipx-core", "schema": SCHEMA_V2},
        )
        assert second.status_code == 201, second.text
        assert second.json()["version"] == 2
        assert second.json()["status"] == "DRAFT"

        summary = client.get("/api/knowledge-graph/ontologies", headers=headers).json()
        entry = next(item for item in summary["ontologies"] if item["name"] == "ipx-core")
        assert entry["active_version"] == 1
        assert entry["latest_version"] == 2
        assert entry["versions"] == 2
        assert entry["entity_types"] == 2

        delta = client.get(
            "/api/knowledge-graph/ontologies/ipx-core/diff?from=1&to=2", headers=headers,
        )
        assert delta.status_code == 200, delta.text
        assert delta.json()["diff"]["entity_types"]["added"] == ["EQUIPMENT"]

        activated = client.post(
            "/api/knowledge-graph/ontologies/ipx-core/versions/2/activate",
            headers=headers,
            json={"reason": "add equipment"},
        )
        assert activated.status_code == 200, activated.text
        assert activated.json()["status"] == "ACTIVE"

        old = client.get("/api/knowledge-graph/ontologies/ipx-core/versions/1", headers=headers)
        assert old.json()["status"] == "RETIRED"

        retired = client.post(
            "/api/knowledge-graph/ontologies/ipx-core/versions/2/retire",
            headers=headers,
            json={},
        )
        assert retired.status_code == 200, retired.text
        assert retired.json()["status"] == "RETIRED"

        detail = client.get("/api/knowledge-graph/ontologies/ipx-core", headers=headers).json()
        assert detail["active_version"] is None
        assert detail["latest_version"] == 2

        assert client.get(
            "/api/knowledge-graph/ontologies/missing", headers=headers,
        ).status_code == 404

    db = database.connect(tenant_id)
    try:
        actions = {
            row["action"] for row in db.execute(
                "SELECT action FROM kg_governance_audit WHERE tenant_id=?", (tenant_id,),
            ).fetchall()
        }
    finally:
        db.close()
    assert {"ontology.version.create", "ontology.version.activate", "ontology.version.retire"} <= actions


def test_ontology_management_requires_admin_and_is_tenant_scoped():
    owner = register_account("Ontology Owner Tenant")
    outsider = register_account("Ontology Outsider Tenant")

    member_id = str(uuid.uuid4())
    db = database.connect(owner["user"]["tenant_id"])
    try:
        db.execute(
            "INSERT INTO users(id,tenant_id,email,display_name,password_hash) "
            "VALUES(?,?,?,'Member','h')",
            (member_id, owner["user"]["tenant_id"], f"member-{member_id[:8]}@example.test"),
        )
        db.commit()
    finally:
        db.close()

    from conftest import issue_token

    member = {"Authorization": f"Bearer {issue_token(member_id, owner['user']['tenant_id'])}"}
    owner_headers = _headers(owner)

    with _client() as client:
        created = client.post(
            "/api/knowledge-graph/ontologies",
            headers=owner_headers,
            json={"name": "owner-core", "schema": SCHEMA_V1},
        )
        assert created.status_code == 201, created.text

        assert client.post(
            "/api/knowledge-graph/ontologies",
            headers=member,
            json={"name": "member-core", "schema": SCHEMA_V1},
        ).status_code == 403
        assert client.get(
            "/api/knowledge-graph/ontologies", headers=member,
        ).status_code == 200

        assert client.get(
            "/api/knowledge-graph/ontologies/owner-core", headers=_headers(outsider),
        ).status_code == 404
        assert client.get(
            "/api/knowledge-graph/ontologies", headers=_headers(outsider),
        ).json()["ontologies"] == []
