"""Declarative ``MCPServer`` manifest v1 for installing external MCP servers.

The manifest is deliberately narrower than a general plugin format: it only
describes what the current gateway can actually enforce — one Streamable HTTP
endpoint, one credential reference, a deny-by-default tool policy. Anything the
platform cannot execute (stdio, container runtimes, inline secrets) is refused
with an explicit error instead of being silently ignored.

Installing a manifest never creates a new table: it reuses
``mcp_servers`` / ``tool_definitions`` through the existing gateway.
"""
from __future__ import annotations

import re
from typing import Any
from urllib.parse import urlparse

API_VERSION = "ipx.io/v1"
KIND = "MCPServer"
SUPPORTED_TRANSPORTS = frozenset({"streamable_http", "http"})
NAME_PATTERN = re.compile(r"^[a-z0-9][a-z0-9_-]{0,63}$")
ENV_PATTERN = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")

_SPEC_KEYS = {"source", "endpoint", "transport", "credentials", "policy", "tools", "observability"}
_POLICY_KEYS = {"tenantIsolation", "readOnly", "timeoutSeconds"}
_TOOLS_KEYS = {"defaultPolicy", "allow", "approvalRequired"}
_OBSERVABILITY_KEYS = {"tracing", "audit"}


class ManifestError(ValueError):
    """A manifest that describes something the platform cannot honour."""

    def __init__(self, message: str, status_code: int = 422):
        super().__init__(message)
        self.status_code = status_code


def _mapping(value: Any, path: str) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise ManifestError(f"{path} must be an object")
    return value


def _string_list(value: Any, path: str) -> list[str]:
    if value is None:
        return []
    if not isinstance(value, list) or not all(isinstance(item, str) and item.strip() for item in value):
        raise ManifestError(f"{path} must be an array of non-empty strings")
    return [item.strip() for item in value]


def _reject_unknown(keys: set[str], allowed: set[str], path: str) -> None:
    unknown = sorted(set(keys) - allowed)
    if unknown:
        raise ManifestError(
            f"{path}.{unknown[0]} is not supported by manifest v1 "
            f"(supported: {', '.join(sorted(allowed))})"
        )


def validate_manifest(payload: Any) -> dict[str, Any]:
    """Validate a manifest and flatten it into the fields the gateway uses."""
    body = _mapping(payload, "manifest")
    if body.get("apiVersion") != API_VERSION:
        raise ManifestError(f"apiVersion must be {API_VERSION}")
    if body.get("kind") != KIND:
        raise ManifestError(f"kind must be {KIND}")

    metadata = _mapping(body.get("metadata"), "metadata")
    name = metadata.get("name")
    if not isinstance(name, str) or not NAME_PATTERN.match(name):
        raise ManifestError("metadata.name must match ^[a-z0-9][a-z0-9_-]{0,63}$")
    if "publisher" in metadata and not isinstance(metadata["publisher"], str):
        raise ManifestError("metadata.publisher must be a string")

    spec = _mapping(body.get("spec"), "spec")
    _reject_unknown(set(spec), _SPEC_KEYS, "spec")

    endpoint = spec.get("endpoint")
    parsed = urlparse(endpoint) if isinstance(endpoint, str) else None
    if not parsed or parsed.scheme not in {"http", "https"} or not parsed.hostname:
        raise ManifestError("spec.endpoint must be an absolute HTTP(S) URL")

    transport = _mapping(spec.get("transport"), "spec.transport")
    transport_type = str(transport.get("type") or "").strip().lower()
    if transport_type not in SUPPORTED_TRANSPORTS:
        raise ManifestError(
            f"transport type '{transport_type or 'missing'}' is not supported; "
            "manifest v1 only accepts streamable_http"
        )

    source = spec.get("source")
    if source is not None:
        source = _mapping(source, "spec.source")
        _reject_unknown(set(source), {"repository", "version", "registry"}, "spec.source")
        for key, value in source.items():
            if not isinstance(value, str):
                raise ManifestError(f"spec.source.{key} must be a string")

    credentials = spec.get("credentials")
    auth_env = ""
    if credentials is not None:
        if not isinstance(credentials, list):
            raise ManifestError("spec.credentials must be an array")
        if len(credentials) > 1:
            raise ManifestError("manifest v1 supports exactly one credential reference")
        if credentials:
            credential = _mapping(credentials[0], "spec.credentials[0]")
            _reject_unknown(set(credential), {"name", "secretRef"}, "spec.credentials[0]")
            secret_ref = credential.get("secretRef")
            if not isinstance(secret_ref, str) or not ENV_PATTERN.match(secret_ref):
                raise ManifestError(
                    "credentials[0].secretRef must be an environment variable name; "
                    "secrets are never written into the manifest"
                )
            if "name" in credential and not isinstance(credential["name"], str):
                raise ManifestError("credentials[0].name must be a string")
            auth_env = secret_ref

    policy = spec.get("policy")
    read_only = False
    timeout_seconds: int | None = None
    if policy is not None:
        policy = _mapping(policy, "spec.policy")
        _reject_unknown(set(policy), _POLICY_KEYS, "spec.policy")
        if policy.get("tenantIsolation") is not True:
            raise ManifestError("spec.policy.tenantIsolation must be true")
        read_only = bool(policy.get("readOnly", False))
        if not isinstance(policy.get("readOnly", False), bool):
            raise ManifestError("spec.policy.readOnly must be a boolean")
        if "timeoutSeconds" in policy:
            timeout = policy["timeoutSeconds"]
            if isinstance(timeout, bool) or not isinstance(timeout, int) or not 1 <= timeout <= 3600:
                raise ManifestError("spec.policy.timeoutSeconds must be an integer within 1..3600")
            timeout_seconds = timeout

    tools = spec.get("tools")
    allow: list[str] = []
    approval_required: list[str] = []
    if tools is not None:
        tools = _mapping(tools, "spec.tools")
        _reject_unknown(set(tools), _TOOLS_KEYS, "spec.tools")
        default_policy = tools.get("defaultPolicy", "deny")
        if default_policy != "deny":
            raise ManifestError("spec.tools.defaultPolicy must be deny: tools are opt-in")
        allow = _string_list(tools.get("allow"), "spec.tools.allow")
        approval_required = _string_list(tools.get("approvalRequired"), "spec.tools.approvalRequired")
        if allow and set(approval_required) - set(allow):
            raise ManifestError("spec.tools.approvalRequired must reference tools listed in allow")

    observability = spec.get("observability")
    tracing = False
    if observability is not None:
        observability = _mapping(observability, "spec.observability")
        _reject_unknown(set(observability), _OBSERVABILITY_KEYS, "spec.observability")
        for key in ("tracing", "audit"):
            if key in observability and not isinstance(observability[key], bool):
                raise ManifestError(f"spec.observability.{key} must be a boolean")
        tracing = bool(observability.get("tracing", False))

    return {
        "name": name,
        "publisher": metadata.get("publisher", ""),
        "endpoint_url": endpoint,
        "auth_env": auth_env,
        "read_only": read_only,
        "timeout_seconds": timeout_seconds,
        "allow": allow,
        "approval_required": approval_required,
        "tracing": tracing,
    }


def apply_manifest_policy(db, tenant_id: str, server_id: str, manifest: dict[str, Any]) -> dict[str, Any]:
    """Apply the manifest's allowlist and risk split to the synced tools.

    ``readOnly`` tools are low risk (no approval), anything listed in
    ``approvalRequired`` is high risk (approval), and every tool not listed in
    ``allow`` is disabled. Re-installing therefore converges instead of
    accumulating stale permissions.
    """
    allow = set(manifest["allow"])
    approval = set(manifest["approval_required"])
    rows = db.execute(
        "SELECT DISTINCT ON (remote_name) id,remote_name,risk_level,enabled FROM tool_definitions "
        "WHERE tenant_id=? AND server_id=? ORDER BY remote_name, created_at DESC",
        (tenant_id, server_id),
    ).fetchall()
    enabled = disabled = risk_updated = 0
    for row in rows:
        should_enable = not allow or row["remote_name"] in allow
        level = "HIGH" if row["remote_name"] in approval else ("LOW" if manifest["read_only"] else "HIGH")
        db.execute(
            "UPDATE tool_definitions SET enabled=?,risk_level=?,timeout_ms=? WHERE id=?",
            (should_enable, level, int((manifest["timeout_seconds"] or 30) * 1000), row["id"]),
        )
        if should_enable:
            enabled += 1
        else:
            disabled += 1
        if row["risk_level"] != level:
            risk_updated += 1
    return {
        "allow": sorted(allow),
        "approvalRequired": sorted(approval),
        "readOnly": manifest["read_only"],
        "enabled": enabled,
        "disabled": disabled,
        "riskUpdated": risk_updated,
    }
