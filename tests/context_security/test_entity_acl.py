"""Real PostgreSQL tests for document-provenance Entity / Alias authorization."""
from __future__ import annotations

import uuid

import pytest
from fastapi.testclient import TestClient
from testlib import issue_token, register_account, runtime_connection

from services.api import database
from services.api.document_acl import replace_document_acl
from services.api.entity_acl import visible_entity_ids
from services.api.context_facts import add_alias, merge_entities
from packages.connector_hub.models import AclEntry
from services.api.main import app

pytestmark = pytest.mark.security


def _setup_tenant():
    account = register_account("Entity ACL Tenant")
    tenant_id = account["user"]["tenant_id"]
    admin_id = account["user"]["id"]
    db = database.connect(tenant_id)
    viewer_id = str(uuid.uuid4())
    db.execute(
        "INSERT INTO users(id,tenant_id,email,display_name,password_hash) "
        "VALUES(?,?,?,'Viewer','test')",
        (viewer_id, tenant_id, f"viewer-{viewer_id[:8]}@example.test"),
    )
    kb_id = str(uuid.uuid4())
    db.execute(
        "INSERT INTO knowledge_bases(id,tenant_id,name,created_by) VALUES(?,?,?,?)",
        (kb_id, tenant_id, "Entity ACL KB", admin_id),
    )
    db.commit()
    return account, db, viewer_id, kb_id


def _doc(db, tenant_id: str, kb_id: str, creator: str, name: str) -> str:
    document_id = str(uuid.uuid4())
    db.execute(
        "INSERT INTO documents(id,tenant_id,knowledge_base_id,filename,media_type,content,byte_size,"
        "version,status,checksum,created_by) VALUES(?,?,?,?,'text/plain','source',6,1,'indexed',?,?)",
        (document_id, tenant_id, kb_id, name, uuid.uuid4().hex, creator),
    )
    return document_id


def _entity(db, tenant_id: str, name: str) -> str:
    entity_id = str(uuid.uuid4())
    db.execute(
        "INSERT INTO entities(id,tenant_id,name,entity_type) VALUES(?,?,?,'term')",
        (entity_id, tenant_id, name),
    )
    return entity_id


def _attach(db, tenant_id: str, document_id: str, entity_id: str) -> None:
    db.execute(
        "INSERT INTO document_entities(tenant_id,document_id,entity_id,weight) VALUES(?,?,?,1.0)",
        (tenant_id, document_id, entity_id),
    )


def _alias(db, tenant_id: str, entity_id: str, alias: str, document_id: str) -> None:
    db.execute(
        "INSERT INTO entity_aliases(tenant_id,alias,entity_id) VALUES(?,?,?)",
        (tenant_id, alias, entity_id),
    )
    db.execute(
        "INSERT INTO entity_alias_evidence(tenant_id,alias,document_id) VALUES(?,?,?)",
        (tenant_id, alias, document_id),
    )


def _list(client: TestClient, viewer_id: str, tenant_id: str, **params):
    return client.get(
        "/api/context/entities",
        headers={"Authorization": f"Bearer {issue_token(viewer_id, tenant_id)}"},
        params=params,
    )


def test_entity_and_alias_projection_filters_each_document_source():
    account, db, viewer_id, kb_id = _setup_tenant()
    tenant_id, admin_id = account["user"]["tenant_id"], account["user"]["id"]
    public_doc = _doc(db, tenant_id, kb_id, admin_id, "public.md")
    private_doc = _doc(db, tenant_id, kb_id, admin_id, "private.md")
    replace_document_acl(db, tenant_id, private_doc, [AclEntry("user", admin_id)])
    shared = _entity(db, tenant_id, "Shared Entity")
    hidden_only = _entity(db, tenant_id, "Hidden Only Entity")
    _attach(db, tenant_id, public_doc, shared)
    _attach(db, tenant_id, private_doc, shared)
    _attach(db, tenant_id, private_doc, hidden_only)
    _alias(db, tenant_id, shared, "Visible Alias", public_doc)
    _alias(db, tenant_id, shared, "Restricted Alias", private_doc)
    _alias(db, tenant_id, hidden_only, "Hidden Entity Alias", private_doc)
    db.commit()

    with TestClient(app) as client:
        response = _list(client, viewer_id, tenant_id)
        alias_search = _list(client, viewer_id, tenant_id, q="Restricted Alias")
        hidden_search = _list(client, viewer_id, tenant_id, q="Hidden Entity Alias")

    assert response.status_code == 200
    projection = {item["name"]: item for item in response.json()}
    assert set(projection) == {"Shared Entity"}
    assert projection["Shared Entity"]["aliases"] == ["Visible Alias"]
    assert alias_search.json() == []
    assert hidden_search.json() == []
    db.close()


def test_entity_acl_is_applied_before_limit_and_unprovenanced_entities_fail_closed():
    account, db, viewer_id, kb_id = _setup_tenant()
    tenant_id, admin_id = account["user"]["tenant_id"], account["user"]["id"]
    hidden_doc = _doc(db, tenant_id, kb_id, admin_id, "hidden.md")
    visible_doc = _doc(db, tenant_id, kb_id, admin_id, "visible.md")
    replace_document_acl(db, tenant_id, hidden_doc, [AclEntry("user", admin_id)])
    _attach(db, tenant_id, hidden_doc, _entity(db, tenant_id, "A Hidden"))
    visible_entity = _entity(db, tenant_id, "Z Visible")
    _attach(db, tenant_id, visible_doc, visible_entity)
    _entity(db, tenant_id, "Unprovenanced")
    db.commit()

    with TestClient(app) as client:
        response = _list(client, viewer_id, tenant_id, limit=1)
        admin_response = _list(client, admin_id, tenant_id, limit=1)
        all_visible = _list(client, viewer_id, tenant_id)

    assert response.status_code == 200
    assert [row["name"] for row in response.json()] == ["Z Visible"]
    assert "Unprovenanced" not in {row["name"] for row in all_visible.json()}
    assert admin_response.status_code == 200
    assert len(admin_response.json()) == 1
    db.close()


def test_entity_acl_query_failure_returns_no_entities(monkeypatch):
    account, db, viewer_id, kb_id = _setup_tenant()
    tenant_id, admin_id = account["user"]["tenant_id"], account["user"]["id"]
    doc = _doc(db, tenant_id, kb_id, admin_id, "source.md")
    entity = _entity(db, tenant_id, "Fail Closed")
    _attach(db, tenant_id, doc, entity)
    db.commit()

    def fail_acl(*_args, **_kwargs):
        raise RuntimeError("simulated ACL outage")

    monkeypatch.setattr("services.api.entity_acl.visible_document_ids", fail_acl)
    with TestClient(app) as client:
        response = _list(client, viewer_id, tenant_id)
    assert response.status_code == 200
    assert response.json() == []
    db.close()


def test_alias_creation_records_document_provenance_and_rejects_cross_tenant_document():
    account, db, viewer_id, kb_id = _setup_tenant()
    tenant_id, admin_id = account["user"]["tenant_id"], account["user"]["id"]
    doc = _doc(db, tenant_id, kb_id, admin_id, "alias-source.md")
    entity = _entity(db, tenant_id, "Alias Target")
    _attach(db, tenant_id, doc, entity)
    db.commit()

    with TestClient(app) as client:
        added = client.post(
            f"/api/context/entities/{entity}/aliases",
            headers={"Authorization": f"Bearer {issue_token(admin_id, tenant_id)}"},
            json={"alias": "Grounded Alias", "source_document_id": doc},
        )
        ungrounded = client.post(
            f"/api/context/entities/{entity}/aliases",
            headers={"Authorization": f"Bearer {issue_token(admin_id, tenant_id)}"},
            json={"alias": "Unprovenanced Alias"},
        )
        outsider = register_account("Other Entity ACL Tenant")
        outsider_doc = str(uuid.uuid4())
        cross_tenant = client.post(
            f"/api/context/entities/{entity}/aliases",
            headers={"Authorization": f"Bearer {issue_token(admin_id, tenant_id)}"},
            json={"alias": "Cross Tenant Alias", "source_document_id": outsider_doc},
        )
        viewer = _list(client, viewer_id, tenant_id)

    assert added.status_code == 201
    assert ungrounded.status_code == 201
    assert cross_tenant.status_code == 404
    aliases = next(row["aliases"] for row in viewer.json() if row["name"] == "Alias Target")
    assert aliases == ["Grounded Alias"]
    db.close()


def test_merge_preserves_restricted_alias_provenance():
    account, db, viewer_id, kb_id = _setup_tenant()
    tenant_id, admin_id = account["user"]["tenant_id"], account["user"]["id"]
    visible_doc = _doc(db, tenant_id, kb_id, admin_id, "visible.md")
    hidden_doc = _doc(db, tenant_id, kb_id, admin_id, "hidden.md")
    replace_document_acl(db, tenant_id, hidden_doc, [AclEntry("user", admin_id)])
    target = _entity(db, tenant_id, "Canonical Name")
    source = _entity(db, tenant_id, "Restricted Source Name")
    _attach(db, tenant_id, visible_doc, target)
    _attach(db, tenant_id, hidden_doc, source)
    _alias(db, tenant_id, source, "Restricted Source Alias", hidden_doc)
    db.commit()

    merge_entities(db, tenant_id, target, source)
    with TestClient(app) as client:
        response = _list(client, viewer_id, tenant_id)
        searched = _list(client, viewer_id, tenant_id, q="Restricted Source Name")
    assert response.status_code == 200
    assert [row["name"] for row in response.json()] == ["Canonical Name"]
    assert response.json()[0]["aliases"] == []
    assert searched.json() == []
    db.close()


def test_entity_ids_are_tenant_scoped_and_fact_evidence_counts_as_source():
    account_a, db_a, user_a, kb_a = _setup_tenant()
    tenant_a, admin_a = account_a["user"]["tenant_id"], account_a["user"]["id"]
    account_b = register_account("Second Entity ACL Tenant")
    tenant_b, admin_b = account_b["user"]["tenant_id"], account_b["user"]["id"]
    db_b = database.connect(tenant_b)
    kb_b = str(uuid.uuid4())
    db_b.execute(
        "INSERT INTO knowledge_bases(id,tenant_id,name,created_by) VALUES(?,?,?,?)",
        (kb_b, tenant_b, "Other KB", admin_b),
    )
    other_entity = _entity(db_b, tenant_b, "Other Tenant Entity")
    db_b.commit()
    # Facts provide source evidence even when graph indexing did not populate
    # document_entities.
    doc_a = _doc(db_a, tenant_a, kb_a, admin_a, "fact.md")
    entity = _entity(db_a, tenant_a, "Fact Sourced Entity")
    fact_id = str(uuid.uuid4())
    db_a.execute(
        "INSERT INTO facts(id,tenant_id,subject_entity_id,predicate,object_literal,valid_from) "
        "VALUES(?,?,?,'MENTIONS','',now())",
        (fact_id, tenant_a, entity),
    )
    db_a.execute(
        "INSERT INTO fact_evidence(tenant_id,fact_id,document_id,quote) VALUES(?,?,?,'')",
        (tenant_a, fact_id, doc_a),
    )
    db_a.commit()
    assert visible_entity_ids(db_a, tenant_a, user_a) == {entity}
    assert visible_entity_ids(db_a, tenant_a, user_a, [str(uuid.uuid4())]) == set()
    assert visible_entity_ids(db_a, tenant_a, user_a, [other_entity]) == set()
    db_b.close()
    db_a.close()


def test_alias_evidence_rls_is_tenant_scoped_for_ipx_app():
    account_a, db_a, _viewer_a, kb_a = _setup_tenant()
    tenant_a, admin_a = account_a["user"]["tenant_id"], account_a["user"]["id"]
    account_b, db_b, _viewer_b, kb_b = _setup_tenant()
    tenant_b, admin_b = account_b["user"]["tenant_id"], account_b["user"]["id"]
    for db, tenant_id, kb_id, user_id, name, alias in (
        (db_a, tenant_a, kb_a, admin_a, "Tenant A Entity", "Tenant A Alias"),
        (db_b, tenant_b, kb_b, admin_b, "Tenant B Entity", "Tenant B Alias"),
    ):
        document = _doc(db, tenant_id, kb_id, user_id, f"{alias}.md")
        entity = _entity(db, tenant_id, name)
        _attach(db, tenant_id, document, entity)
        _alias(db, tenant_id, entity, alias, document)
        db.commit()

    with runtime_connection() as runtime:
        runtime.execute(
            "SELECT set_config('app.tenant_id', %s::text, false)", (tenant_a,),
        )
        runtime.commit()
        rows = runtime.execute("SELECT tenant_id,alias FROM entity_alias_evidence").fetchall()
    assert {str(row[1]) for row in rows} == {"Tenant A Alias"}
    db_b.close()
    db_a.close()
