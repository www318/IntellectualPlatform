"""文档级 ACL：数据源权限在检索结果进入模型前生效。"""
from __future__ import annotations

import json
import uuid

from services.api import database
from services.api.document_acl import filter_visible_hits, visible_document_ids

TENANT = str(uuid.uuid4())
USER = str(uuid.uuid4())
OTHER = str(uuid.uuid4())
KB = str(uuid.uuid4())
DS = str(uuid.uuid4())
DOCS = {name: str(uuid.uuid4()) for name in ("public", "user", "role", "dept", "hidden", "manual")}


def _setup():
    database.initialize()
    root = database.connect()
    root.execute("INSERT INTO tenants(id,name,slug) VALUES(?, 'T', ?)", (TENANT, TENANT))
    for user_id, email in ((USER, "acl@example.test"), (OTHER, "other@example.test")):
        root.execute(
            "INSERT INTO users(id,tenant_id,email,display_name,password_hash) VALUES(?,?,?,'U','x')",
            (user_id, TENANT, email),
        )
    role_id, other_role_id = str(uuid.uuid4()), str(uuid.uuid4())
    root.execute("INSERT INTO roles(id,tenant_id,name) VALUES(?,?,'engineering')", (role_id, TENANT))
    root.execute("INSERT INTO roles(id,tenant_id,name) VALUES(?,?,'sales')", (other_role_id, TENANT))
    root.execute("INSERT INTO user_roles(tenant_id,user_id,role_id) VALUES(?,?,?)", (TENANT, USER, role_id))
    org_id, dept_id = str(uuid.uuid4()), str(uuid.uuid4())
    root.execute(
        "INSERT INTO organizations(id,tenant_id,name) VALUES(?,?,'Org')",
        (org_id, TENANT),
    )
    root.execute(
        "INSERT INTO departments(id,tenant_id,organization_id,name) VALUES(?,?,?,'研发部')",
        (dept_id, TENANT, org_id),
    )
    root.execute("INSERT INTO department_members(tenant_id,department_id,user_id) VALUES(?,?,?)", (TENANT, dept_id, USER))
    root.execute(
        "INSERT INTO knowledge_bases(id,tenant_id,name,created_by) VALUES(?,?,'KB',?)",
        (KB, TENANT, USER),
    )
    root.commit()

    db = database.connect(TENANT)
    for name, document_id in DOCS.items():
        db.execute(
            "INSERT INTO documents(id,tenant_id,knowledge_base_id,filename,media_type,content,byte_size,"
            "version,status,checksum,created_by) VALUES(?,?,?,?,'text/markdown','x',1,1,'indexed','',?)",
            (document_id, TENANT, KB, f"{name}.md", USER),
        )
    db.execute(
        "INSERT INTO data_sources(id,tenant_id,name,kind,knowledge_base_id,created_by) "
        "VALUES(?,?,'Local','filesystem',?,?)",
        (DS, TENANT, KB, USER),
    )
    acls = {
        "public": [],
        "user": [{"subject_type": "user", "subject_id": USER, "permission": "read"}],
        "role": [{"subject_type": "group", "subject_id": "engineering", "permission": "read"}],
        "dept": [{"subject_type": "group", "subject_id": "研发部", "permission": "read"}],
        "hidden": [{"subject_type": "group", "subject_id": "sales", "permission": "read"}],
    }
    for name, acl in acls.items():
        db.execute(
            "INSERT INTO data_source_records(tenant_id,data_source_id,external_id,document_id,checksum,size,acl_json) "
            "VALUES(?,?,?,?,'',1,?)",
            (TENANT, DS, f"{name}.md", DOCS[name], acl),
        )
    db.commit()
    return db


def _hits(*names):
    return [{"document_id": DOCS[name], "text": name} for name in names]


def test_acl_grants_and_hides_documents():
    db = _setup()
    visible = visible_document_ids(
        db, TENANT, USER,
        [DOCS["public"], DOCS["user"], DOCS["role"], DOCS["dept"], DOCS["hidden"], DOCS["manual"]],
    )
    assert visible == {DOCS[name] for name in ("public", "user", "role", "dept", "manual")}

    filtered = filter_visible_hits(db, TENANT, USER, _hits("hidden", "role", "public", "manual"))
    assert [hit["text"] for hit in filtered] == ["role", "public", "manual"]


def test_another_user_only_sees_public_and_manual_documents():
    db = _setup()
    filtered = filter_visible_hits(
        db, TENANT, OTHER,
        _hits("public", "user", "role", "dept", "hidden", "manual"),
    )
    assert [hit["text"] for hit in filtered] == ["public", "manual"]


def test_missing_user_identity_cannot_read_non_empty_acl():
    db = _setup()
    filtered = filter_visible_hits(db, TENANT, None, _hits("public", "user", "manual"))
    assert [hit["text"] for hit in filtered] == ["public", "manual"]


def test_explicit_document_acl_overrides_legacy_records():
    from packages.connector_hub.models import AclEntry
    from services.api.document_acl import replace_document_acl

    db = _setup()
    replace_document_acl(db, TENANT, DOCS["hidden"], [AclEntry("user", OTHER)])
    assert filter_visible_hits(db, TENANT, USER, _hits("hidden")) == []
    assert [hit["text"] for hit in filter_visible_hits(db, TENANT, OTHER, _hits("hidden"))] == ["hidden"]

    replace_document_acl(db, TENANT, DOCS["manual"], [AclEntry("group", "engineering")])
    assert [hit["text"] for hit in filter_visible_hits(db, TENANT, USER, _hits("manual"))] == ["manual"]
    assert filter_visible_hits(db, TENANT, OTHER, _hits("manual")) == []


def test_knowledge_answer_filters_before_generating(monkeypatch):
    db = _setup()
    from services.api.routers import common

    hits = _hits("user", "hidden")
    from services.harness_plugins import rag_knowledge

    monkeypatch.setattr(rag_knowledge, "hybrid_retrieve", lambda *args, **kwargs: hits)
    monkeypatch.setattr(
        rag_knowledge, "generate_answer",
        lambda db_, tenant_, question_, filtered_hits, **kwargs: {
            "answer": "ok", "citations": filtered_hits, "mode": "extractive",
        },
    )
    result = common.knowledge_answer(db, TENANT, KB, "问题", 5, USER)
    assert [citation["text"] for citation in result["citations"]] == ["user"]


def test_document_catalog_and_direct_read_obey_acl():
    from fastapi import HTTPException
    from services.api.routers import knowledge

    db = _setup()
    auth = {"tenant": TENANT, "sub": OTHER}
    documents = knowledge.list_documents(KB, auth=auth, db=db)
    names = {document["filename"] for document in documents}
    assert "public.md" in names and "manual.md" in names
    assert "user.md" not in names and "role.md" not in names
    assert knowledge.list_knowledge_bases(auth, db)[0]["document_count"] == len(documents)
    try:
        knowledge.get_document(DOCS["user"], auth, db)
    except HTTPException as error:
        assert error.status_code == 404
    else:
        assert False, "restricted document metadata was exposed"


def test_source_link_checks_acl_current_version_and_page(monkeypatch):
    from fastapi import HTTPException
    from packages.connector_hub.models import AclEntry
    from services.api.document_acl import replace_document_acl
    from services.api.routers import knowledge

    db = _setup()
    document_id = DOCS["manual"]
    replace_document_acl(db, TENANT, document_id, [AclEntry("group", "engineering")])
    db.execute("UPDATE documents SET filename='source.pdf',media_type='application/pdf',object_key='source.pdf' WHERE id=?", (document_id,))
    db.execute(
        "INSERT INTO document_chunks(tenant_id,knowledge_base_id,document_id,version,chunk_index,text,page_start,page_end) "
        "VALUES(?,?,?,1,3,'quoted evidence',12,12)",
        (TENANT, KB, document_id),
    )
    db.commit()
    monkeypatch.setattr(knowledge.object_storage, "presign_get", lambda *args, **kwargs: "https://example.test/source.pdf?sig=one")
    allowed = knowledge.document_source_link(document_id, 3, 1, {"tenant": TENANT, "sub": USER}, db)
    assert allowed["source_url"].endswith("#page=12")
    for auth, version, expected in [
        ({"tenant": TENANT, "sub": OTHER}, 1, 404),
        ({"tenant": TENANT, "sub": USER}, 2, 409),
    ]:
        try:
            knowledge.document_source_link(document_id, 3, version, auth, db)
        except HTTPException as error:
            assert error.status_code == expected
        else:
            assert False, "invalid source link was issued"
