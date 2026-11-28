import pytest
from fastapi import HTTPException

from conftest import issue_token
from services.api import identity
from services.api.security import decode_token


def test_java_style_hs256_token_is_accepted_with_tenant_claim_mapped():
    token = issue_token("user-id", "tenant-id", roles=["admin"], permissions=["identity:read"])
    header, payload, signature = token.split(".")
    assert header and signature
    claims = decode_token(token)
    assert claims["sub"] == "user-id"
    assert claims["tenant_id"] == "tenant-id"
    assert claims["tenant"] == "tenant-id"
    assert claims["permissions"] == ["identity:read"]


def test_tampered_or_expired_token_is_rejected():
    token = issue_token("user-id", "tenant-id")
    header, payload, signature = token.split(".")
    with pytest.raises(HTTPException) as forged:
        decode_token(f"{header}.{payload}.{signature[:-2]}AA")
    assert forged.value.status_code == 401
    with pytest.raises(HTTPException):
        decode_token(issue_token("user-id", "tenant-id", ttl=-5))


def test_service_signature_matches_the_java_hmac_contract():
    """hex(hmac_sha256("shared-secret", "1700000000.tenant.user"))."""
    signature = identity.service_signature("shared-secret", "1700000000", "tenant", "user")
    assert signature == "2c427db9a32c25dd131fc23fc8bb62c57a63eefd0e36887bb063468bf67f3998"


def test_missing_internal_secret_fails_closed(monkeypatch):
    monkeypatch.delenv("IPX_INTERNAL_HMAC_SECRET", raising=False)
    monkeypatch.delenv("IPX_INTERNAL_HMAC_SECRET_FILE", raising=False)
    with pytest.raises(identity.IdentityError) as error:
        identity.service_token("tenant", "user")
    assert error.value.status_code == 503
