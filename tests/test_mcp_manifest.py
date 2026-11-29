"""Manifest v1 validation: only what the gateway can enforce is accepted."""
from __future__ import annotations

import pytest

from services.api.mcp_manifest import ManifestError, validate_manifest


def _manifest(**overrides):
    spec = {
        "endpoint": "https://crm.example.com/mcp",
        "transport": {"type": "streamable_http"},
        "credentials": [{"name": "token", "secretRef": "CRM_MCP_TOKEN"}],
        "policy": {"tenantIsolation": True, "readOnly": True, "timeoutSeconds": 30},
        "tools": {
            "defaultPolicy": "deny",
            "allow": ["customer_lookup", "customer_update"],
            "approvalRequired": ["customer_update"],
        },
        "observability": {"tracing": True, "audit": True},
    }
    spec.update(overrides)
    return {
        "apiVersion": "ipx.io/v1",
        "kind": "MCPServer",
        "metadata": {"name": "crm", "publisher": "example"},
        "spec": spec,
    }


def test_manifest_is_flattened_into_gateway_fields():
    manifest = validate_manifest(_manifest())
    assert manifest["name"] == "crm"
    assert manifest["endpoint_url"] == "https://crm.example.com/mcp"
    assert manifest["auth_env"] == "CRM_MCP_TOKEN"
    assert manifest["read_only"] is True
    assert manifest["timeout_seconds"] == 30
    assert manifest["allow"] == ["customer_lookup", "customer_update"]
    assert manifest["approval_required"] == ["customer_update"]
    assert manifest["tracing"] is True


def test_stdio_transport_is_rejected_explicitly():
    with pytest.raises(ManifestError) as failure:
        validate_manifest(_manifest(transport={"type": "stdio"}))
    assert "not supported" in str(failure.value)
    assert "streamable_http" in str(failure.value)


def test_container_runtime_is_rejected_as_unknown_spec_field():
    with pytest.raises(ManifestError) as failure:
        validate_manifest(_manifest(runtime={"type": "container", "image": "ghcr.io/x/y"}))
    assert "spec.runtime" in str(failure.value)


def test_inline_secret_is_rejected():
    with pytest.raises(ManifestError):
        validate_manifest(_manifest(credentials=[{"name": "token", "value": "plain-text"}]))


def test_more_than_one_credential_is_rejected():
    with pytest.raises(ManifestError) as failure:
        validate_manifest(_manifest(credentials=[
            {"secretRef": "A_TOKEN"}, {"secretRef": "B_TOKEN"},
        ]))
    assert "one credential" in str(failure.value)


def test_tools_are_deny_by_default():
    with pytest.raises(ManifestError):
        validate_manifest(_manifest(tools={"defaultPolicy": "allow"}))


def test_approval_must_reference_an_allowed_tool():
    with pytest.raises(ManifestError):
        validate_manifest(_manifest(tools={"allow": ["customer_lookup"], "approvalRequired": ["customer_update"]}))


def test_bad_name_and_missing_tenant_isolation_are_rejected():
    body = _manifest()
    body["metadata"]["name"] = "CRM Server"
    with pytest.raises(ManifestError):
        validate_manifest(body)
    with pytest.raises(ManifestError):
        validate_manifest(_manifest(policy={"readOnly": True}))
