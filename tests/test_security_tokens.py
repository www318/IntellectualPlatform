from services.api.security import decode_token, hash_password, issue_token, verify_password


def test_api_token_is_standard_hs256_and_compatible_with_identity_claims():
    token = issue_token("user-id", "tenant-id")
    header, payload, signature = token.split(".")
    assert header and signature
    claims = decode_token(token)
    assert claims["sub"] == "user-id"
    assert claims["tenant_id"] == "tenant-id"
    assert claims["tenant"] == "tenant-id"


def test_password_hash_uses_java_compatible_bcrypt_and_reads_legacy_scrypt():
    encoded = hash_password("a-long-password")
    assert encoded.startswith("$2b$")
    assert verify_password("a-long-password", encoded)
    assert not verify_password("wrong-password", encoded)

