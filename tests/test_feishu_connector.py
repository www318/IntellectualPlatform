from __future__ import annotations


def test_citation_sources_include_verified_pdf_pages():
    from services.feishu_connector.worker import _citation_sources

    assert _citation_sources([
        {"document_id": "doc-1", "filename": "policy.pdf", "page_start": 12, "page_end": 12},
        {"document_id": "doc-1", "filename": "policy.pdf", "page_start": 11, "page_end": 11},
        {"document_id": "doc-2", "filename": "notes.md", "page_start": None},
    ]) == [
        {"document_id": "doc-1", "name": "policy.pdf", "pages": ["12", "11"], "index": 1},
        {"document_id": "doc-2", "name": "notes.md", "pages": [], "index": 2},
    ]

import uuid

TENANT = str(uuid.uuid4())
USER = str(uuid.uuid4())
KB_PRIVATE = str(uuid.uuid4())
KB_GROUP = str(uuid.uuid4())


def _seed_tenant() -> None:
    """Reply deliveries record which tenant owns the message."""
    from services.api import database

    db = database.connect()
    db.execute("INSERT INTO tenants(id,name,slug) VALUES(?, 'Tenant', ?) ON CONFLICT DO NOTHING", (TENANT, TENANT))
    db.commit()
    db.close()


def test_feishu_private_and_group_chat_scope_are_allowlisted(tmp_path, monkeypatch):
    from services.api import database
    from services.feishu_connector.worker import _resolve_scope

    database.initialize()
    db = database.connect()
    db.execute("INSERT INTO tenants(id,name,slug) VALUES(?, 'Tenant', ?)", (TENANT, TENANT))
    db.execute("INSERT INTO users(id,tenant_id,email,display_name,password_hash) VALUES(?,?,'user@example.test','User','hash')", (USER, TENANT))
    db.execute("INSERT INTO knowledge_bases(id,tenant_id,name,created_by) VALUES(?,?,'Private',?)", (KB_PRIVATE, TENANT, USER))
    db.execute("INSERT INTO knowledge_bases(id,tenant_id,name,created_by) VALUES(?,?,'Group',?)", (KB_GROUP, TENANT, USER))
    db.execute("INSERT INTO feishu_user_mappings(id,tenant_id,user_id,open_id,default_knowledge_base_id) VALUES(?,?,?,?,?)", (str(uuid.uuid4()), TENANT, USER, "ou_user", KB_PRIVATE))
    db.execute("INSERT INTO feishu_chat_bindings(id,tenant_id,chat_id,knowledge_base_id) VALUES(?,?,?,?)", (str(uuid.uuid4()), TENANT, "oc_allowed", KB_GROUP))
    db.commit()
    db.close()

    assert _resolve_scope("ou_user", "oc_private", "p2p") == {"tenant_id": TENANT, "user_id": USER, "knowledge_base_id": KB_PRIVATE}
    assert _resolve_scope("ou_user", "oc_allowed", "group") == {"tenant_id": TENANT, "user_id": USER, "knowledge_base_id": KB_GROUP}
    assert _resolve_scope("ou_user", "oc_other", "group") is None
    assert _resolve_scope("ou_unmapped", "oc_allowed", "group") is None


def test_feishu_event_claim_is_idempotent_and_reclaimable(tmp_path, monkeypatch):
    from services.api import database
    from services.feishu_connector.worker import claim_event, complete_event

    database.initialize()
    assert claim_event("evt-1") == "claimed"
    assert claim_event("evt-1") == "busy"
    complete_event("evt-1")
    assert claim_event("evt-1") == "done"


def test_history_item_normalizes_to_message_event():
    from services.feishu_connector.worker import delivery_identifier, history_item_event

    event = history_item_event({
        "message_id": "om_test", "chat_id": "oc_test", "chat_type": "p2p", "msg_type": "text",
        "body": {"content": '{"text":"hello"}'},
        "sender": {"id": "ou_test", "sender_type": "user"},
    })
    assert event["event"]["sender"]["sender_id"]["open_id"] == "ou_test"
    assert event["event"]["message"]["message_type"] == "text"
    assert delivery_identifier(event) == "message:om_test"


class _FakeResponse:
    def __init__(self, payload=None):
        self._payload = payload or {"code": 0}

    def raise_for_status(self):
        return None

    def json(self):
        return self._payload


class _FakeClient:
    def __init__(self, fail=False):
        self.fail = fail
        self.requests = []

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def post(self, url, headers=None, json=None):
        self.requests.append(json)
        if self.fail:
            raise RuntimeError("Cannot send a request, as the client has been closed.")
        return _FakeResponse({"code": 0, **({"answer": "answer", "citations": []} if "agent" in url else {})})


def test_send_reply_retries_uncertain_delivery_with_same_uuid(tmp_path, monkeypatch):
    import pytest
    from services.api import database
    from services.feishu_connector import worker

    database.initialize()
    _seed_tenant()
    monkeypatch.setattr(worker, "_tenant_access_token", lambda client: "token")

    with pytest.raises(RuntimeError):
        worker._send_reply(_FakeClient(fail=True), "om_1", "message:om_1", "hi", TENANT)

    db = database.connect()
    row = db.execute("SELECT status,attempts,request_uuid FROM feishu_message_deliveries WHERE event_id='message:om_1'").fetchone()
    db.close()
    assert row["status"] == "UNCERTAIN" and row["attempts"] == 1
    uuid = row["request_uuid"]

    client = _FakeClient()
    worker._send_reply(client, "om_1", "message:om_1", "hi", TENANT)
    worker._send_reply(client, "om_1", "message:om_1", "hi", TENANT)

    assert len(client.requests) == 1
    assert client.requests[0]["uuid"] == uuid
    db = database.connect()
    row = db.execute("SELECT status,attempts FROM feishu_message_deliveries WHERE event_id='message:om_1'").fetchone()
    db.close()
    assert row["status"] == "SENT" and row["attempts"] == 2


def test_send_reply_stops_after_max_attempts(tmp_path, monkeypatch):
    import pytest
    from services.api import database
    from services.feishu_connector import worker

    database.initialize()
    monkeypatch.setattr(worker, "_tenant_access_token", lambda client: "token")
    monkeypatch.setattr(worker, "MAX_DELIVERY_ATTEMPTS", 1)

    _seed_tenant()
    with pytest.raises(RuntimeError):
        worker._send_reply(_FakeClient(fail=True), "om_2", "message:om_2", "hi", TENANT)
    with pytest.raises(worker.FeishuDeliveryPermanentError):
        worker._send_reply(_FakeClient(), "om_2", "message:om_2", "hi", TENANT)


def test_process_message_replies_without_citations(tmp_path, monkeypatch):
    from services.api import database
    from services.feishu_connector import worker

    # The worker looks up the chat conversation before calling the API, so the
    # test must own its database: without this it reads whatever SQLite file the
    # process happened to inherit.
    database.initialize()
    monkeypatch.setattr(worker, "_resolve_scope", lambda *args: {"tenant_id": TENANT, "user_id": USER, "knowledge_base_id": KB_PRIVATE})
    monkeypatch.setattr(worker, "_user_token", lambda *args: "token")
    monkeypatch.setattr(worker.httpx, "Client", lambda **kwargs: _FakeClient())
    sent = []
    monkeypatch.setattr(
        worker, "_send_reply",
        lambda client, message_id, event_id, text, tenant_id=None, card=None: sent.append(
            (message_id, event_id, text)
        ),
    )

    worker.process_message({
        "header": {"event_type": "im.message.receive_v1"},
        "event": {
            "sender": {"sender_id": {"open_id": "ou_1"}},
            "message": {
                "message_id": "om_3", "chat_id": "oc_1", "chat_type": "p2p",
                "message_type": "text", "content": '{"text":"hello"}',
            },
        },
    })

    assert sent == [("om_3", "message:om_3", "answer")]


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

    database.initialize()
    db = database.connect()
    tenant = str(uuid.uuid4())
    requester, approver, intruder = (str(uuid.uuid4()) for _ in range(3))
    execution, approval = str(uuid.uuid4()), str(uuid.uuid4())
    db.execute("INSERT INTO tenants(id,name,slug) VALUES(?, 'Tenant', ?)", (tenant, tenant))
    for user_id in (requester, approver, intruder):
        db.execute("INSERT INTO users(id,tenant_id,email,display_name,password_hash) VALUES(?,?,?,?, 'hash')", (user_id, tenant, f"{user_id}@example.test", user_id))
    agent_id = database.seed_agent_platform(db, tenant, requester)
    tool_id = db.execute("SELECT id FROM tool_definitions WHERE tenant_id=?", (tenant,)).fetchone()["id"]
    db.execute(
        "INSERT INTO tool_executions(id,tenant_id,agent_id,tool_id,requested_by,tool_name,status,arguments_json) "
        "VALUES(?,?,?,?,?,'knowledge_search','waiting_approval','{}')",
        (execution, tenant, agent_id, tool_id, requester),
    )
    db.execute(
        "INSERT INTO tool_approvals(id,tenant_id,execution_id,requested_by,approver_user_id,expires_at) "
        "VALUES(?,?,?,?,?,'2099-01-01T00:00:00+00:00')",
        (approval, tenant, execution, requester, approver),
    )
    for user_id in (approver, intruder):
        db.execute("INSERT INTO feishu_user_mappings(id,tenant_id,user_id,open_id) VALUES(?,?,?,?)", (str(uuid.uuid4()), tenant, user_id, f"ou_{user_id}"))
    db.execute("INSERT INTO feishu_approval_cards(approval_id,tenant_id,approver_open_id,message_id) VALUES(?,?,'ou_approver','om_card')", (approval, tenant))
    db.commit()
    db.close()
    event = {"header": {"event_type": "card.action.trigger"}, "event": {"operator": {"open_id": "ou_intruder"}, "action": {"value": {"approval_id": approval, "decision": "APPROVED"}}}}
    with pytest.raises(PermissionError):
        process_card_action(event)
