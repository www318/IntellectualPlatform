"""Batch 3 · P1：安全审计事件——拒绝访问、跨租户尝试、管理操作可追溯。

事件落在 ``audit_logs``（``action='security.*'``，``details.outcome``）。
"""
from __future__ import annotations

import json
import uuid

import pytest
from testlib import issue_token, register_account

from services.api import database

pytestmark = pytest.mark.security


SECRET = "audit-test-internal-secret"


@pytest.fixture(autouse=True)
def _secret(monkeypatch):
    monkeypatch.setenv("IPX_INTERNAL_HMAC_SECRET", SECRET)


def _security_events(db, event: str) -> list[dict]:
    rows = db.execute(
        "SELECT action,resource_id,user_id,details FROM audit_logs "
        "WHERE action=? ORDER BY created_at",
        (f"security.{event}",),
    ).fetchall()
    out = []
    for row in rows:
        details = row["details"]
        if isinstance(details, str):
            details = json.loads(details)
        out.append({"action": row["action"], "actor": details.get("actor"), "details": details})
    return out


def test_admin_denial_is_audited():
    from fastapi.testclient import TestClient

    from services.api.main import app

    account = register_account("Audit Admin Tenant")
    tenant_id = account["user"]["tenant_id"]
    stranger = str(uuid.uuid4())
    token = issue_token(stranger, tenant_id)

    with TestClient(app) as client:
        response = client.get(
            "/api/context/candidates/facts", headers={"Authorization": f"Bearer {token}"},
        )
    assert response.status_code == 403

    db = database.connect(tenant_id)
    try:
        events = _security_events(db, "admin_access_denied")
        assert events and events[-1]["details"]["outcome"] == "denied"
        assert events[-1]["actor"] == stranger
    finally:
        db.close()


def test_internal_replay_attempt_is_audited():
    import json as jsonlib

    from fastapi.testclient import TestClient

    from services.api.internal_auth import signed_headers
    from services.api.main import app

    account = register_account("Audit Replay Tenant")
    tenant_id, user_id = account["user"]["tenant_id"], account["user"]["id"]
    payload = {"tenant_id": tenant_id, "user_id": user_id, "run_id": str(uuid.uuid4())}
    raw = jsonlib.dumps(payload, ensure_ascii=False).encode("utf-8")
    headers = signed_headers("POST", "/internal/context/extractions", tenant_id=tenant_id, body=raw)
    headers["content-type"] = "application/json"

    with TestClient(app) as client:
        first = client.post("/internal/context/extractions", content=raw, headers=headers)
        replay = client.post("/internal/context/extractions", content=raw, headers=headers)
    assert first.status_code == 202
    assert replay.status_code == 403

    db = database.connect(tenant_id)
    try:
        events = _security_events(db, "internal_replay")
        assert events and events[-1]["details"]["outcome"] == "denied"
        assert events[-1]["actor"] == "svc:context-worker"
    finally:
        db.close()


def test_document_acl_denial_is_audited_but_still_404():
    from fastapi.testclient import TestClient

    from services.api.main import app

    account = register_account("Audit Doc Tenant")
    tenant_id, owner = account["user"]["tenant_id"], account["user"]["id"]
    stranger = str(uuid.uuid4())
    db = database.connect(tenant_id)
    try:
        kb_id = str(uuid.uuid4())
        document_id = str(uuid.uuid4())
        db.execute(
            "INSERT INTO knowledge_bases(id,tenant_id,name,created_by) VALUES(?,?,?,?)",
            (kb_id, tenant_id, "AuditKB", owner),
        )
        db.execute(
            "INSERT INTO documents(id,tenant_id,knowledge_base_id,filename,media_type,content,byte_size,"
            "version,status,checksum,created_by) VALUES(?,?,?, 'secret.md','text/markdown','x',1,1,"
            "'indexed',?,?)",
            (document_id, tenant_id, kb_id, uuid.uuid4().hex, owner),
        )
        db.execute(
            "INSERT INTO document_acl(tenant_id,document_id,subject_type,subject_id,permission) "
            "VALUES(?,?, 'user', ?, 'read')",
            (tenant_id, document_id, owner),
        )
        db.commit()

        token = issue_token(stranger, tenant_id)
        with TestClient(app) as client:
            response = client.get(
                f"/api/documents/{document_id}", headers={"Authorization": f"Bearer {token}"},
            )
        # 对外仍是 404（不暴露存在性），但内部记了拒绝事件。
        assert response.status_code == 404

        events = _security_events(db, "document_read_denied")
        assert events and events[-1]["details"]["document_id"] == document_id
        assert events[-1]["actor"] == stranger
    finally:
        db.close()
