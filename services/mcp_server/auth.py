from __future__ import annotations

import hashlib
import hmac


def canonical_signature(secret: str, timestamp: str, nonce: str, method: str, path: str, body: bytes) -> str:
    body_hash = hashlib.sha256(body).hexdigest()
    canonical = "\n".join((timestamp, nonce, method.upper(), path, body_hash)).encode("utf-8")
    return hmac.new(secret.encode("utf-8"), canonical, hashlib.sha256).hexdigest()


def verify_signature(secret: str, timestamp: str, nonce: str, method: str, path: str, body: bytes, signature: str) -> bool:
    expected = canonical_signature(secret, timestamp, nonce, method, path, body)
    return hmac.compare_digest(expected, signature.lower())
