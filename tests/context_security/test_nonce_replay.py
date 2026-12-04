"""Batch 1：nonce 防重放——同一签名请求原样重发必须被拒（replay）。"""
from __future__ import annotations

import json
import uuid

import pytest
from testlib import register_account

SECRET = "security-test-nonce-secret"


@pytest.fixture(autouse=True)
def _secret(monkeypatch):
    monkeypatch.setenv("IPX_INTERNAL_HMAC_SECRET", SECRET)


def test_identical_signed_request_is_rejected_on_resend():
    from services.api.internal_auth import signed_headers

    account = register_account("Nonce Replay Tenant")
    tenant_id, user_id = account["user"]["tenant_id"], account["user"]["id"]
    payload = {"tenant_id": tenant_id, "user_id": user_id, "run_id": str(uuid.uuid4())}
    raw = json.dumps(payload, ensure_ascii=False).encode("utf-8")

    headers = signed_headers("POST", "/internal/context/extractions", tenant_id=tenant_id, body=raw)
    headers["content-type"] = "application/json"

    from fastapi.testclient import TestClient

    from services.api.main import app

    with TestClient(app) as client:
        first = client.post("/internal/context/extractions", content=raw, headers=headers)
        replay = client.post("/internal/context/extractions", content=raw, headers=headers)
        # 换新 nonce 的正常请求仍可用。
        fresh_headers = signed_headers(
            "POST", "/internal/context/extractions", tenant_id=tenant_id, body=raw,
        )
        fresh_headers["content-type"] = "application/json"
        fresh = client.post("/internal/context/extractions", content=raw, headers=fresh_headers)

    assert first.status_code == 202
    assert replay.status_code == 403
    assert fresh.status_code == 202


def test_claim_nonce_is_single_use():
    from services.api import database
    from services.api.internal_auth import InternalAuthError, claim_nonce

    tenant_id = str(uuid.uuid4())
    db = database.connect(tenant_id)
    try:
        claim_nonce(db, tenant_id=tenant_id, method="POST", path="/internal/x", nonce="n" * 16)
        with pytest.raises(InternalAuthError) as excinfo:
            claim_nonce(db, tenant_id=tenant_id, method="POST", path="/internal/x", nonce="n" * 16)
        assert excinfo.value.reason == "replay"
    finally:
        db.close()


def test_nonces_are_distinct_per_request():
    from services.api import database
    from services.api.internal_auth import claim_nonce

    tenant_id = str(uuid.uuid4())
    db = database.connect(tenant_id)
    try:
        for index in range(3):
            claim_nonce(
                db, tenant_id=tenant_id, method="POST", path="/internal/x",
                nonce=f"nonce-{index:04d}----",
            )
        rows = db.execute("SELECT COUNT(*) AS n FROM internal_request_nonces").fetchone()
        assert int(rows["n"]) == 3
    finally:
        db.close()
