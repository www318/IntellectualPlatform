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


def test_approval_card_redacts_sensitive_arguments():
    from services.feishu_connector.approval_cards import build_card

    card = build_card({"id": "approval-1", "tool_name": "send_contract", "risk_level": "HIGH", "expires_at": "2026-11-29T00:00:00+00:00", "arguments_json": '{"recipient":"customer@example.com","api_token":"secret-value"}'})
    rendered = str(card)
    assert "secret-value" not in rendered
    assert "[已脱敏]" in rendered
    assert "APPROVED" in rendered and "REJECTED" in rendered


def test_card_action_rejects_another_feishu_user(tmp_path, monkeypatch):
    import pytest
    from services.api import database
    from services.feishu_connector.worker import process_card_action

    monkeypatch.setattr(database, "DB_PATH", str(tmp_path / "approval.db"))
    database.initialize()
    db = database.connect()
    db.execute("INSERT INTO tenants(id,name,slug) VALUES('tenant','Tenant','tenant')")
    for user_id in ("requester", "approver", "intruder"):
        db.execute("INSERT INTO users(id,tenant_id,email,display_name,password_hash) VALUES(?,'tenant',?,?, 'hash')", (user_id, f"{user_id}@example.test", user_id))
    agent_id = database.seed_agent_platform(db, "tenant", "requester")
    tool_id = db.execute("SELECT id FROM tool_definitions WHERE tenant_id='tenant'").fetchone()["id"]
    db.execute("INSERT INTO tool_executions(id,tenant_id,agent_id,tool_id,requested_by,tool_name,status,arguments_json) VALUES('execution','tenant',?,?,'requester','knowledge_search','waiting_approval','{}')", (agent_id, tool_id))
    db.execute("INSERT INTO tool_approvals(id,tenant_id,execution_id,requested_by,approver_user_id,expires_at) VALUES('approval','tenant','execution','requester','approver','2099-01-01T00:00:00+00:00')")
    for user_id in ("approver", "intruder"):
        db.execute("INSERT INTO feishu_user_mappings(id,tenant_id,user_id,open_id) VALUES(?,'tenant',?,?)", (user_id, user_id, f"ou_{user_id}"))
    db.execute("INSERT INTO feishu_approval_cards(approval_id,tenant_id,approver_open_id,message_id) VALUES('approval','tenant','ou_approver','om_card')")
    db.commit()
    db.close()
    event = {"header": {"event_type": "card.action.trigger"}, "event": {"operator": {"open_id": "ou_intruder"}, "action": {"value": {"approval_id": "approval", "decision": "APPROVED"}}}}
    with pytest.raises(PermissionError):
        process_card_action(event)
