from __future__ import annotations

import uuid


def test_feishu_private_and_group_chat_scope_are_allowlisted(tmp_path, monkeypatch):
    from services.api import database
    from services.feishu_connector.worker import _resolve_scope

    monkeypatch.setattr(database, "DB_PATH", str(tmp_path / "feishu.db"))
    database.initialize()
    db = database.connect()
    db.execute("INSERT INTO tenants(id,name,slug) VALUES('t1','Tenant','tenant')")
    db.execute("INSERT INTO users(id,tenant_id,email,display_name,password_hash) VALUES('u1','t1','user@example.test','User','hash')")
    db.execute("INSERT INTO knowledge_bases(id,tenant_id,name) VALUES('kb1','t1','Private')")
    db.execute("INSERT INTO knowledge_bases(id,tenant_id,name) VALUES('kb2','t1','Group')")
    db.execute("INSERT INTO feishu_user_mappings(id,tenant_id,user_id,open_id,default_knowledge_base_id) VALUES(?,?,?,?,?)", (str(uuid.uuid4()), "t1", "u1", "ou_user", "kb1"))
    db.execute("INSERT INTO feishu_chat_bindings(id,tenant_id,chat_id,knowledge_base_id) VALUES(?,?,?,?)", (str(uuid.uuid4()), "t1", "oc_allowed", "kb2"))
    db.commit()
    db.close()

    assert _resolve_scope("ou_user", "oc_private", "p2p") == {"tenant_id": "t1", "user_id": "u1", "knowledge_base_id": "kb1"}
    assert _resolve_scope("ou_user", "oc_allowed", "group") == {"tenant_id": "t1", "user_id": "u1", "knowledge_base_id": "kb2"}
    assert _resolve_scope("ou_user", "oc_other", "group") is None
    assert _resolve_scope("ou_unmapped", "oc_allowed", "group") is None


def test_feishu_event_claim_is_idempotent_and_reclaimable(tmp_path, monkeypatch):
    from services.api import database
    from services.feishu_connector.worker import claim_event, complete_event

    monkeypatch.setattr(database, "DB_PATH", str(tmp_path / "events.db"))
    database.initialize()
    assert claim_event("evt-1") == "claimed"
    assert claim_event("evt-1") == "busy"
    complete_event("evt-1")
    assert claim_event("evt-1") == "done"
