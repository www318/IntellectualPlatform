"""Internal MCP request signing: ``ipx-mcp-context-v1``.

The signed context binds the caller identity to the request bytes. Before this
version the canonical string only covered ``timestamp|nonce|method|path|body``,
so ``X-IPX-Tenant-ID`` and ``X-IPX-User-ID`` travelled as unsigned headers and
the server trusted them for tenant scoping. Any holder of the shared secret
could therefore claim another tenant.

The context now carries the whole identity chain:

    ipx-mcp-context-v1
      +-- tenant_id
      +-- user_id
      +-- agent_id
      +-- approval_id
      +-- timestamp
      +-- nonce
      |
      v
    HMAC-SHA256 over (version, identity, request line, body digest)

Changing any identity field without the secret invalidates the signature.
"""
from __future__ import annotations

import hashlib
import hmac
from dataclasses import dataclass

SIGNATURE_VERSION = "ipx-mcp-context-v1"
SUPPORTED_SIGNATURE_VERSIONS = frozenset({SIGNATURE_VERSION})

HEADER_VERSION = "x-ipx-signature-version"
HEADER_TENANT = "x-ipx-tenant-id"
HEADER_USER = "x-ipx-user-id"
HEADER_AGENT = "x-ipx-agent-id"
HEADER_APPROVAL = "x-ipx-approval-id"
HEADER_TIMESTAMP = "x-ipx-timestamp"
HEADER_NONCE = "x-ipx-nonce"
HEADER_SIGNATURE = "x-ipx-signature"

#: Identity fields that must never be empty on an internal MCP request.
REQUIRED_IDENTITY_FIELDS = ("tenant_id", "user_id", "agent_id", "timestamp", "nonce")


@dataclass(frozen=True)
class McpContext:
    """The signed identity chain of one internal MCP request."""

    tenant_id: str
    user_id: str
    agent_id: str
    approval_id: str
    timestamp: str
    nonce: str

    def canonical(self, method: str, path: str, body: bytes) -> str:
        body_hash = hashlib.sha256(body).hexdigest()
        return "\n".join(
            (
                SIGNATURE_VERSION,
                self.tenant_id,
                self.user_id,
                self.agent_id,
                self.approval_id,
                self.timestamp,
                self.nonce,
                method.upper(),
                path,
                body_hash,
            )
        )

    def missing_required_fields(self) -> list[str]:
        return [name for name in REQUIRED_IDENTITY_FIELDS if not getattr(self, name).strip()]


def canonical_signature(secret: str, context: McpContext, method: str, path: str, body: bytes) -> str:
    canonical = context.canonical(method, path, body).encode("utf-8")
    return hmac.new(secret.encode("utf-8"), canonical, hashlib.sha256).hexdigest()


def verify_signature(secret: str, context: McpContext, method: str, path: str, body: bytes, signature: str) -> bool:
    expected = canonical_signature(secret, context, method, path, body)
    return hmac.compare_digest(expected, (signature or "").strip().lower())


def sign_headers(secret: str, context: McpContext, method: str, path: str, body: bytes) -> dict[str, str]:
    """Build the complete signed header set for one internal MCP request."""
    return {
        HEADER_VERSION: SIGNATURE_VERSION,
        HEADER_TENANT: context.tenant_id,
        HEADER_USER: context.user_id,
        HEADER_AGENT: context.agent_id,
        HEADER_APPROVAL: context.approval_id,
        HEADER_TIMESTAMP: context.timestamp,
        HEADER_NONCE: context.nonce,
        HEADER_SIGNATURE: canonical_signature(secret, context, method, path, body),
    }


def context_from_headers(headers: dict[str, str]) -> McpContext:
    """Rebuild the signed context from request headers.

    ``headers`` keys are expected to be lower-cased.
    """
    return McpContext(
        tenant_id=headers.get(HEADER_TENANT, ""),
        user_id=headers.get(HEADER_USER, ""),
        agent_id=headers.get(HEADER_AGENT, ""),
        approval_id=headers.get(HEADER_APPROVAL, ""),
        timestamp=headers.get(HEADER_TIMESTAMP, ""),
        nonce=headers.get(HEADER_NONCE, ""),
    )
