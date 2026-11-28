"""Feishu: follow-up questions keep context, and files sent to the bot are ingested."""
from __future__ import annotations

import json
import uuid
import time

from services.api import database
from services.feishu_connector import worker


TENANT = str(uuid.uuid4())
CONV1 = str(uuid.uuid4())
CONV2 = str(uuid.uuid4())


def _db(tmp_path, monkeypatch):
    database.initialize()
    connection = database.connect()
    connection.execute("INSERT INTO tenants(id,name,slug) VALUES(?, 'T', ?)", (TENANT, TENANT))
    connection.commit()
    return connection


def test_text_message_is_parsed():
    message = {"message_type": "text", "content": json.dumps({"text": " 年假几天？ "})}
    assert worker._message_question(message) == "年假几天？"


def test_text_message_has_no_attachment():
    message = {"message_type": "text", "content": json.dumps({"text": "hi"})}
    assert worker._message_attachment(message) is None


def test_file_message_describes_the_attachment():
    message = {"message_type": "file", "content": json.dumps({"file_key": "k1", "file_name": "政策.pdf"})}
    assert worker._message_attachment(message) == {"kind": "file", "file_key": "k1", "name": "政策.pdf"}


def test_image_message_is_described_but_unsupported():
    attachment = worker._message_attachment({"message_type": "image", "content": json.dumps({"image_key": "i1"})})
    assert attachment == {"kind": "image", "file_key": "i1", "name": ""}
    assert "图片" in worker._attachment_error(attachment)


def test_unsupported_extension_is_rejected_before_download():
    attachment = {"kind": "file", "file_key": "k", "name": "report.docx"}
    assert "只支持 PDF" in worker._attachment_error(attachment)


def test_supported_extensions_have_no_error():
    for name in ("a.pdf", "b.md", "c.txt", "D.PDF"):
        assert worker._attachment_error({"kind": "file", "file_key": "k", "name": name}) == ""


def test_conversation_is_reused_within_the_ttl(tmp_path, monkeypatch):
    connection = _db(tmp_path, monkeypatch)
    worker._remember_conversation(connection, TENANT, "chat-1", "user-1", CONV1)

    assert worker._conversation_for(connection, TENANT, "chat-1", "user-1") == CONV1
    # A different user in the same chat must not inherit the context.
    assert worker._conversation_for(connection, TENANT, "chat-1", "user-2") is None


def test_stale_conversation_is_dropped(tmp_path, monkeypatch):
    connection = _db(tmp_path, monkeypatch)
    worker._remember_conversation(connection, TENANT, "chat-1", "user-1", CONV1)
    old = time.strftime("%Y-%m-%d %H:%M:%S", time.gmtime(time.time() - 60 * 60 * 5))
    connection.execute("UPDATE feishu_conversations SET updated_at=? WHERE chat_id='chat-1'", (old,))
    connection.commit()

    assert worker._conversation_for(connection, TENANT, "chat-1", "user-1") is None


def test_conversation_is_updated_when_the_api_starts_a_new_one(tmp_path, monkeypatch):
    connection = _db(tmp_path, monkeypatch)
    worker._remember_conversation(connection, TENANT, "chat-1", "user-1", CONV1)
    worker._remember_conversation(connection, TENANT, "chat-1", "user-1", CONV2)

    assert worker._conversation_for(connection, TENANT, "chat-1", "user-1") == CONV2
    rows = connection.execute("SELECT COUNT(*) AS n FROM feishu_conversations").fetchone()
    assert rows["n"] == 1


def test_attachment_is_downloaded_uploaded_and_acknowledged(monkeypatch):
    replies: list[str] = []
    uploads: list[tuple[str, bytes, str]] = []

    monkeypatch.setattr(worker, "ATTACHMENT_MAX_BYTES", 1024)
    monkeypatch.setattr(worker, "_download_resource", lambda *a, **k: b"%PDF-1.7 data")
    monkeypatch.setattr(
        worker, "_upload_document",
        lambda client, token, kb, name, payload, media: uploads.append((name, payload, media)) or {"status": "indexed", "version": 2},
    )
    monkeypatch.setattr(worker, "_send_reply", lambda client, mid, eid, text, tenant=None: replies.append(text))

    worker._handle_attachment(
        None, {"kind": "file", "file_key": "k", "name": "policy.pdf"}, "m1", "e1",
        {"tenant_id": TENANT, "user_id": str(uuid.uuid4()), "knowledge_base_id": str(uuid.uuid4())}, "token",
    )

    assert uploads == [("policy.pdf", b"%PDF-1.7 data", "application/pdf")]
    assert len(replies) == 1
    assert "policy.pdf" in replies[0] and "indexed" in replies[0]


def test_oversized_attachment_is_refused(monkeypatch):
    replies: list[str] = []
    monkeypatch.setattr(worker, "ATTACHMENT_MAX_BYTES", 4)
    monkeypatch.setattr(worker, "_download_resource", lambda *a, **k: b"0123456789")
    monkeypatch.setattr(worker, "_upload_document", lambda *a, **k: (_ for _ in ()).throw(AssertionError("must not upload")))
    monkeypatch.setattr(worker, "_send_reply", lambda client, mid, eid, text, tenant=None: replies.append(text))

    worker._handle_attachment(
        None, {"kind": "file", "file_key": "k", "name": "big.pdf"}, "m1", "e1",
        {"tenant_id": TENANT, "user_id": str(uuid.uuid4()), "knowledge_base_id": str(uuid.uuid4())}, "token",
    )

    assert "上限" in replies[0]


def test_upload_rejection_is_reported_to_the_user(monkeypatch):
    replies: list[str] = []
    import httpx

    monkeypatch.setattr(worker, "_download_resource", lambda *a, **k: b"%PDF-1.7")
    monkeypatch.setattr(worker, "_send_reply", lambda client, mid, eid, text, tenant=None: replies.append(text))

    request = httpx.Request("POST", "http://api/upload")
    response = httpx.Response(422, json={"detail": "The file is declared as PDF but has no PDF header"}, request=request)

    def reject(*args, **kwargs):
        raise httpx.HTTPStatusError("rejected", request=request, response=response)

    monkeypatch.setattr(worker, "_upload_document", reject)

    worker._handle_attachment(
        None, {"kind": "file", "file_key": "k", "name": "fake.pdf"}, "m1", "e1",
        {"tenant_id": TENANT, "user_id": str(uuid.uuid4()), "knowledge_base_id": str(uuid.uuid4())}, "token",
    )

    assert "PDF header" in replies[0]
