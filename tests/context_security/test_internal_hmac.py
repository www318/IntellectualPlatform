"""Batch 1：内部 HMAC 签名（ipx-mcp-context-v1 六元组）的篡改与冒充拒绝。

攻击面：不带签名、签名后篡改 Method/Path/Body、签名租户与 body 租户不一致
（tenant tamper）、沿用旧常量令牌（legacy internal_token）冒充。
"""
from __future__ import annotations

import json
import time
import uuid

import pytest
from testlib import register_account

SECRET = "security-test-internal-secret"


@pytest.fixture(autouse=True)
def _secret(monkeypatch):
    # 文件优先：开发机上若残留 *_FILE 变量会盖掉这里的测试密钥。
    monkeypatch.delenv("IPX_INTERNAL_HMAC_SECRET_FILE", raising=False)
    monkeypatch.delenv("IPX_SECRET_KEY_FILE", raising=False)
    monkeypatch.setenv("IPX_INTERNAL_HMAC_SECRET", SECRET)


def _headers(method: str, path: str, *, tenant_id: str, body: bytes, **overrides) -> dict:
    from services.api.internal_auth import signed_headers

    headers = signed_headers(method, path, tenant_id=tenant_id, body=body)
    headers.update(overrides)
    return headers


# ------------------------------------------------------------- 单元：验证链


def test_begin_verification_accepts_valid_signature():
    from services.api.internal_auth import begin_verification

    tenant_id = str(uuid.uuid4())
    body = b'{"hello":"world"}'
    headers = _headers("POST", "/internal/context/extractions", tenant_id=tenant_id, body=body)
    signed_tenant, nonce, identity = begin_verification(
        "POST", "/internal/context/extractions", tenant_id="", body=body, headers=headers,
    )
    assert signed_tenant == tenant_id
    assert nonce == headers["x-ipx-nonce"]
    assert identity.agent_id == "context-worker"


def _resign(headers: dict, secret: str, method: str, path: str, body: bytes) -> dict:
    """用指定密钥重签一组已有的签名头。"""
    from services.api.internal_auth import SIGNATURE_HEADER, _context_from_headers, canonical_body
    from services.mcp_server.auth import canonical_signature

    context = _context_from_headers(headers)
    return {
        **headers,
        SIGNATURE_HEADER: canonical_signature(secret, context, method, path, canonical_body(body)),
    }


def test_file_secret_wins_over_the_public_env_default(tmp_path, monkeypatch):
    """生产形态：密钥来自挂载文件，env 里留着仓库公开的 compose 默认值。

    用文件密钥签的请求必须通过；用公开默认值伪造的签名必须被拒。
    """
    from services.api.internal_auth import InternalAuthError, begin_verification, signed_headers

    file_secret = "file-mounted-internal-secret-at-least-32b"
    secret_file = tmp_path / "ipx_internal_hmac_secret"
    secret_file.write_text(file_secret + "\n", encoding="utf-8")
    monkeypatch.setenv("IPX_INTERNAL_HMAC_SECRET_FILE", str(secret_file))
    monkeypatch.setenv("IPX_INTERNAL_HMAC_SECRET", "local-compose-hmac-change-this")

    tenant_id = str(uuid.uuid4())
    body = b'{"hello":"world"}'
    path = "/internal/context/extractions"

    headers = signed_headers("POST", path, tenant_id=tenant_id, body=body)
    signed_tenant, _, _ = begin_verification("POST", path, tenant_id="", body=body, headers=headers)
    assert signed_tenant == tenant_id

    forged = _resign(headers, "local-compose-hmac-change-this", "POST", path, body)
    with pytest.raises(InternalAuthError) as excinfo:
        begin_verification("POST", path, tenant_id="", body=body, headers=forged)
    assert excinfo.value.reason == "bad_signature"


def test_file_secret_works_without_any_env_value(tmp_path, monkeypatch):
    """env 里完全没有密钥时，只靠 *_FILE 也能完成签名与验签。"""
    from services.api.internal_auth import begin_verification, signed_headers

    secret_file = tmp_path / "ipx_internal_hmac_secret"
    secret_file.write_text("file-only-internal-secret-at-least-32-bytes", encoding="utf-8")
    monkeypatch.setenv("IPX_INTERNAL_HMAC_SECRET_FILE", str(secret_file))
    monkeypatch.delenv("IPX_INTERNAL_HMAC_SECRET", raising=False)
    monkeypatch.delenv("IPX_SECRET_KEY", raising=False)

    tenant_id = str(uuid.uuid4())
    body = b"{}"
    path = "/internal/context/facts/extract"
    headers = signed_headers("POST", path, tenant_id=tenant_id, body=body)
    signed_tenant, _, _ = begin_verification("POST", path, tenant_id="", body=body, headers=headers)
    assert signed_tenant == tenant_id


@pytest.mark.parametrize("tamper", ["method", "path", "body", "signature"])
def test_tampered_request_is_rejected(tamper):
    from services.api.internal_auth import InternalAuthError, begin_verification

    tenant_id = str(uuid.uuid4())
    body = b'{"hello":"world"}'
    headers = _headers("POST", "/internal/context/extractions", tenant_id=tenant_id, body=body)
    method, path, sent_body = "POST", "/internal/context/extractions", body
    if tamper == "method":
        method = "DELETE"
    elif tamper == "path":
        path = "/internal/context/facts/extract"
    elif tamper == "body":
        sent_body = b'{"hello":"attacker"}'
    elif tamper == "signature":
        headers["x-ipx-signature"] = "0" * 64
    with pytest.raises(InternalAuthError) as excinfo:
        begin_verification(method, path, tenant_id="", body=sent_body, headers=headers)
    assert excinfo.value.reason == "bad_signature"


def test_expired_timestamp_is_rejected():
    from services.api.internal_auth import (
        CLOCK_SKEW_SECONDS,
        InternalAuthError,
        begin_verification,
        signed_headers,
    )

    tenant_id = str(uuid.uuid4())
    body = b""
    stale = str(int(time.time()) - CLOCK_SKEW_SECONDS - 10)
    # 签名本身合法（就签在旧时间戳上），只因过期被拒。
    headers = signed_headers(
        "POST", "/internal/context/extractions",
        tenant_id=tenant_id, body=body, timestamp=stale,
    )
    with pytest.raises(InternalAuthError) as excinfo:
        begin_verification("POST", "/internal/context/extractions", tenant_id="",
                           body=body, headers=headers)
    assert excinfo.value.reason == "bad_timestamp"


def test_unregistered_service_identity_is_rejected():
    """P0-3 服务身份分离：签名有效但服务名未注册 → 403 unknown_service。"""
    from services.api.internal_auth import (
        InternalAuthError,
        authorize_service,
        begin_verification,
        signed_headers,
    )

    tenant_id = str(uuid.uuid4())
    body = b""
    headers = signed_headers(
        "POST", "/internal/context/extractions",
        tenant_id=tenant_id, body=body,
        agent_id="evil-service", user_id="svc:evil",
    )
    # 签名本身可通过；服务身份白名单这一步拒绝。
    _, _, identity = begin_verification(
        "POST", "/internal/context/extractions", tenant_id="", body=body, headers=headers,
    )
    with pytest.raises(InternalAuthError) as excinfo:
        authorize_service(identity)
    assert excinfo.value.reason == "unknown_service"


def test_missing_identity_headers_are_rejected():
    from services.api.internal_auth import InternalAuthError, begin_verification

    with pytest.raises(InternalAuthError):
        begin_verification("POST", "/x", tenant_id="", body=b"", headers={})


def test_tenant_tamper_is_rejected_by_authorize():
    from services.api.internal_auth import InternalAuthError, authorize_tenant

    with pytest.raises(InternalAuthError) as excinfo:
        authorize_tenant(str(uuid.uuid4()), str(uuid.uuid4()))
    assert excinfo.value.reason == "tenant_mismatch"


# ------------------------------------------------------------- 端到端：API


def _client():
    from fastapi.testclient import TestClient

    from services.api.main import app

    return TestClient(app)


def _post_signed(client, path: str, payload: dict, *, tenant_id: str, headers_extra=None):
    raw = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    headers = _headers("POST", path, tenant_id=tenant_id, body=raw)
    headers["content-type"] = "application/json"
    if headers_extra:
        headers.update(headers_extra)
    return client.post(path, content=raw, headers=headers)


def test_signed_internal_call_succeeds_and_unsigned_is_403():
    account = register_account("HMAC E2E Tenant")
    tenant_id, user_id = account["user"]["tenant_id"], account["user"]["id"]
    payload = {"tenant_id": tenant_id, "user_id": user_id, "run_id": str(uuid.uuid4())}

    with _client() as client:
        ok = _post_signed(client, "/internal/context/extractions", payload, tenant_id=tenant_id)
        unsigned = client.post("/internal/context/extractions", json=payload)
    assert ok.status_code == 202 and ok.json()["queued"] is True
    assert unsigned.status_code == 403


def test_legacy_constant_token_is_rejected():
    """旧设备通道常量 HMAC 不再被 /internal/context/* 接受（可重放）。"""
    from services.device_gateway.protocol import internal_token

    account = register_account("HMAC Legacy Tenant")
    tenant_id, user_id = account["user"]["tenant_id"], account["user"]["id"]
    payload = {"tenant_id": tenant_id, "user_id": user_id, "run_id": str(uuid.uuid4())}

    with _client() as client:
        response = client.post(
            "/internal/context/extractions",
            headers={"x-ipx-internal": internal_token()},
            json=payload,
        )
    assert response.status_code == 403


def test_signature_tenant_and_body_tenant_mismatch_is_403():
    account_a = register_account("HMAC Tamper A")
    account_b = register_account("HMAC Tamper B")
    tenant_a = account_a["user"]["tenant_id"]
    tenant_b = account_b["user"]["tenant_id"]

    # 攻击：用 B 的合法签名，但 body 里声称 tenant A。
    payload = {
        "tenant_id": tenant_a,
        "user_id": account_a["user"]["id"],
        "run_id": str(uuid.uuid4()),
    }
    with _client() as client:
        response = _post_signed(client, "/internal/context/extractions", payload, tenant_id=tenant_b)
    assert response.status_code == 403

    from services.api import database

    db = database.connect(tenant_a)
    try:
        rows = db.execute("SELECT COUNT(*) AS n FROM outbox_events").fetchone()
        assert int(rows["n"]) == 0
    finally:
        db.close()


def test_body_tamper_after_signing_is_403():
    account = register_account("HMAC Body Tamper Tenant")
    tenant_id, user_id = account["user"]["tenant_id"], account["user"]["id"]
    signed_payload = {"tenant_id": tenant_id, "user_id": user_id, "run_id": str(uuid.uuid4())}
    raw = json.dumps(signed_payload, ensure_ascii=False).encode("utf-8")
    headers = _headers("POST", "/internal/context/extractions", tenant_id=tenant_id, body=raw)
    headers["content-type"] = "application/json"

    tampered = json.dumps(
        {**signed_payload, "run_id": str(uuid.uuid4())}, ensure_ascii=False,
    ).encode("utf-8")
    with _client() as client:
        response = client.post("/internal/context/extractions", content=tampered, headers=headers)
    assert response.status_code == 403
