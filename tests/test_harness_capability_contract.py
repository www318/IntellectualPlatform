"""HARNESS-01: declared / verified / effective capability contract.

These tests pin the security boundary itself: declared capabilities (which a
user may edit) can never turn on tool execution, verified capabilities are
server-generated, and the effective view is the intersection of every layer.
Runtime fail-closed behaviour (external ``tool_call`` 502 + ``tool_call.blocked``
audit, ACP permission answered ``cancelled``) is covered by
``tests/test_external_harness.py`` and must stay green.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest
from jsonschema import Draft202012Validator

from services.agent_runtime.harness import HarnessCapabilities
from services.agent_runtime.harness_capabilities import (
    CapabilityContractError,
    DeclaredCapabilities,
    RunHarnessAuthorization,
    TenantHarnessPolicy,
    VerifiedCapabilities,
    global_tool_proxy_kill_switch,
    normalize_declared_capabilities,
    resolve_effective_capabilities,
    verify_capabilities,
)
from services.agent_runtime.tool_proxy import (
    ToolError,
    ToolProxyContractError,
    ToolRequest,
    ToolResponse,
)

ROOT = Path(__file__).resolve().parents[1]
SCHEMA = ROOT / "contracts/json-schema/ipx-tool-proxy.v1.json"

_EXTERNAL_CONFIG = {"command": [sys.executable, "-c", "pass"], "protocol": "ipx-jsonl"}
_FULL_VERIFIED = VerifiedCapabilities(
    adapter_support=True,
    protocol_compatible=True,
    tool_request_proxy=True,
    tool_result_input=True,
    filesystem_isolation=True,
    network_isolation=True,
    process_isolation=True,
    resource_limits=True,
    credential_isolation=True,
    verification_status="verified",
)
_PROXY_DECLARED = DeclaredCapabilities(
    streaming=True,
    tools=True,
    usage_reporting=True,
    tool_request_proxy=True,
    tool_proxy_protocols=("ipx-tool-proxy-v1",),
    approval_wait=True,
)
_ALLOW_POLICY = TenantHarnessPolicy(allow_tool_proxy=True, allow_approval_wait=True)
_ALLOW_RUN = RunHarnessAuthorization(allow_tool_proxy=True)


@pytest.fixture(autouse=True)
def _force_unsupported_isolation(monkeypatch):
    """Capability-contract tests must not depend on the host having bwrap."""
    from services.agent_runtime import harness_capabilities as module
    from services.agent_runtime.isolation import IsolationProbe

    monkeypatch.setattr(
        module, "probe_isolation",
        lambda: IsolationProbe(provider="unsupported", reason="test: isolation disabled"),
    )


def _account(email: str) -> dict:
    from conftest import register_account

    return register_account(
        tenant_name="Harness Capability Tenant", name="Harness Capability User", email=email,
    )


def _headers(account: dict) -> dict:
    return {"Authorization": f"Bearer {account['access_token']}"}


# ---------------------------------------------------------------------------
# 1-2: legacy compatibility and safe defaults


def test_legacy_capability_registry_is_unchanged():
    assert set(HarnessCapabilities().as_dict()) == {
        "streaming", "interrupt", "resume", "tools", "usage_reporting",
        "approval", "heartbeat", "checkpoint", "sandbox",
    }
    declared = DeclaredCapabilities.from_sources("acp", {}, ["streaming", "tools"])
    view = declared.as_dict()
    assert view["streaming"] is True and view["tools"] is True
    assert view["tool_request_proxy"] is False
    assert view["tool_proxy_protocols"] == []
    assert view["native_tools_disabled"] is False
    assert view["supported_protocol_versions"] == []


def test_missing_capability_fields_use_safe_defaults():
    declared = DeclaredCapabilities.from_sources("external", {"command": ["python3"]})
    assert declared.tool_request_proxy is False
    assert declared.tool_result_input is False
    assert declared.approval_wait is False
    assert declared.native_tools_disabled is False

    verified = verify_capabilities("external", _EXTERNAL_CONFIG)
    assert verified.verification_status == "unsupported"
    assert verified.tool_request_proxy is False
    assert verified.isolation_ready is False
    assert verified.failure_reason


# ---------------------------------------------------------------------------
# 3-4: invalid declared payloads


def test_unsupported_protocol_versions_are_rejected():
    with pytest.raises(CapabilityContractError):
        normalize_declared_capabilities({"tool_proxy_protocols": ["ipx-tool-proxy-v2"]})
    with pytest.raises(CapabilityContractError):
        normalize_declared_capabilities({"supported_protocol_versions": ["acp-v9"]})


@pytest.mark.parametrize("payload", [
    {"native_tools_disabled": "yes"},
    {"tool_request_proxy": 1},
    {"tool_proxy_protocols": "ipx-tool-proxy-v1"},
    {"tool_proxy_protocols": [1]},
    {"verification_status": "verified"},
    {"native_tools_disabled": True, "unknown": True},
])
def test_invalid_declared_capability_payload_is_rejected(payload):
    with pytest.raises(CapabilityContractError):
        normalize_declared_capabilities(payload)


# ---------------------------------------------------------------------------
# 5: clients cannot forge verification


def test_client_cannot_forge_verified_capabilities():
    from fastapi.testclient import TestClient
    from services.api.main import app

    forged = {
        "verified_capabilities": {"verification_status": "verified"},
        "effective_capabilities": {"controlled_tool_execution": True},
    }
    with TestClient(app) as client:
        account = _account("harness-forge@example.test")
        headers = _headers(account)
        response = client.post(
            "/api/harnesses", headers=headers,
            json={"name": "Forged", "kind": "native", **forged},
        )
        assert response.status_code == 422, response.text

        created = client.post(
            "/api/harnesses", headers=headers, json={"name": "Legit", "kind": "native"},
        )
        assert created.status_code == 201, created.text
        harness_id = created.json()["id"]
        patched = client.patch(
            f"/api/harnesses/{harness_id}", headers=headers, json=forged,
        )
        assert patched.status_code == 422, patched.text

        nested = client.post(
            "/api/harnesses", headers=headers,
            json={
                "name": "Nested Forged", "kind": "external",
                "config": {
                    "command": [sys.executable, "-c", "pass"],
                    "verified_capabilities": {"verification_status": "verified"},
                },
            },
        )
        assert nested.status_code == 422, nested.text
        listed = client.get("/api/harnesses", headers=headers).json()
        stored = next(item for item in listed if item["id"] == harness_id)
        # The server-generated layer is computed, never echoed from the request.
        assert stored["verified_capabilities"]["verification_status"] == "verified"
        assert stored["effective_capabilities"]["controlled_tool_execution"] is False


# ---------------------------------------------------------------------------
# 6-8: declarations never become authorization


def test_declared_sandbox_does_not_enable_isolation():
    declared = DeclaredCapabilities.from_sources("external", {}, ["sandbox", "tools"])
    verified = verify_capabilities("external", _EXTERNAL_CONFIG)
    effective = resolve_effective_capabilities(
        kind="external", declared=declared, verified=verified,
    )
    assert verified.filesystem_isolation is False
    assert effective.controlled_tool_execution is False


def test_declared_native_tools_disabled_does_not_authorize_proxy():
    declared = DeclaredCapabilities.from_sources(
        "external",
        {
            "command": ["python3"],
            "declared_capabilities": {
                "native_tools_disabled": True,
                "tool_request_proxy": True,
                "tool_proxy_protocols": ["ipx-tool-proxy-v1"],
            },
        },
    )
    assert declared.native_tools_disabled is True
    effective = resolve_effective_capabilities(
        kind="external", declared=declared, verified=verify_capabilities("external", _EXTERNAL_CONFIG),
    )
    assert effective.controlled_tool_execution is False
    assert effective.native_tool_execution is False


def test_missing_isolation_keeps_proxy_disabled():
    declared = DeclaredCapabilities.from_sources(
        "external",
        {"declared_capabilities": {
            "tool_request_proxy": True,
            "tool_proxy_protocols": ["ipx-tool-proxy-v1"],
        }},
    )
    verified = verify_capabilities("external", _EXTERNAL_CONFIG)
    effective = resolve_effective_capabilities(
        kind="external", declared=declared, verified=verified,
        tenant_policy=_ALLOW_POLICY, run_authorization=_ALLOW_RUN,
    )
    assert effective.controlled_tool_execution is False
    assert effective.tool_proxy_disabled_reason == verified.failure_reason


# ---------------------------------------------------------------------------
# 9-11: kill switch, run authorization, native regression


def test_global_kill_switch_closes_the_proxy():
    assert global_tool_proxy_kill_switch({"IPX_DISABLE_HARNESS_TOOL_PROXY": "1"}) is True
    assert global_tool_proxy_kill_switch({"IPX_DISABLE_HARNESS_TOOL_PROXY": ""}) is False
    assert global_tool_proxy_kill_switch({}) is False

    allowed = resolve_effective_capabilities(
        kind="external", declared=_PROXY_DECLARED, verified=_FULL_VERIFIED,
        tenant_policy=_ALLOW_POLICY, run_authorization=_ALLOW_RUN,
    )
    assert allowed.controlled_tool_execution is True
    assert allowed.approval_wait is True

    closed = resolve_effective_capabilities(
        kind="external", declared=_PROXY_DECLARED, verified=_FULL_VERIFIED,
        tenant_policy=_ALLOW_POLICY, run_authorization=_ALLOW_RUN,
        kill_switch=True,
    )
    assert closed.controlled_tool_execution is False
    assert closed.approval_wait is False
    assert closed.tool_proxy_disabled_reason == "平台已启用全局工具代理熔断"


def test_effective_capabilities_cannot_exceed_run_authorization():
    denied = resolve_effective_capabilities(
        kind="external", declared=_PROXY_DECLARED, verified=_FULL_VERIFIED,
        tenant_policy=_ALLOW_POLICY,
        run_authorization=RunHarnessAuthorization(allow_tool_proxy=False),
    )
    assert denied.controlled_tool_execution is False
    assert denied.approval_wait is False

    policy_denied = resolve_effective_capabilities(
        kind="external", declared=_PROXY_DECLARED, verified=_FULL_VERIFIED,
        tenant_policy=TenantHarnessPolicy(allow_tool_proxy=False),
        run_authorization=_ALLOW_RUN,
    )
    assert policy_denied.controlled_tool_execution is False


def test_native_harness_regression():
    declared = DeclaredCapabilities.from_sources(
        "native", {}, ["streaming", "usage_reporting", "tools"],
    )
    verified = verify_capabilities("native", {})
    effective = resolve_effective_capabilities(
        kind="native", declared=declared, verified=verified,
    )
    assert effective.message_streaming is True
    assert effective.usage_reporting is True
    assert effective.native_tool_execution is True
    assert effective.controlled_tool_execution is False


# ---------------------------------------------------------------------------
# 12-14: external fail-closed surface, API contract, OpenAPI/TS consistency


def test_harness_api_returns_three_layers_and_keeps_proxy_off():
    from fastapi.testclient import TestClient
    from services.api.main import app

    with TestClient(app) as client:
        account = _account("harness-layers@example.test")
        headers = _headers(account)
        response = client.post(
            "/api/harnesses", headers=headers,
            json={
                "name": "External Capability",
                "kind": "external",
                "version": "1",
                "capabilities": ["streaming", "tools"],
                "declared_capabilities": {
                    "tool_proxy_protocols": ["ipx-tool-proxy-v1"],
                    "native_tools_disabled": True,
                    "tool_request_proxy": True,
                },
                "config": _EXTERNAL_CONFIG,
            },
        )
        assert response.status_code == 201, response.text
        body = response.json()
        assert body["capabilities"] == ["streaming", "tools"]
        assert body["declared_capabilities"]["tool_request_proxy"] is True
        assert body["declared_capabilities"]["native_tools_disabled"] is True
        assert body["verified_capabilities"]["verification_status"] == "unsupported"
        assert body["effective_capabilities"]["controlled_tool_execution"] is False
        assert body["effective_capabilities"]["native_tool_execution"] is False
        assert body["effective_capabilities"]["tool_proxy_disabled_reason"]

        # A declared-only PATCH must not wipe the runtime command.
        patched = client.patch(
            f"/api/harnesses/{body['id']}", headers=headers,
            json={"declared_capabilities": {"approval_wait": True}},
        )
        assert patched.status_code == 200, patched.text
        updated = patched.json()
        assert updated["declared_capabilities"]["approval_wait"] is True
        assert updated["declared_capabilities"]["tool_request_proxy"] is True
        assert updated["config"]["command"] == _EXTERNAL_CONFIG["command"]
        assert updated["effective_capabilities"]["controlled_tool_execution"] is False

        health = client.get(f"/api/harnesses/{body['id']}/health", headers=headers)
        assert health.status_code == 200, health.text
        assert health.json()["effective_capabilities"]["controlled_tool_execution"] is False

        rejected = client.post(
            "/api/harnesses", headers=headers,
            json={
                "name": "Bad Protocol", "kind": "external",
                "config": _EXTERNAL_CONFIG,
                "declared_capabilities": {"tool_proxy_protocols": ["ipx-tool-proxy-v2"]},
            },
        )
        assert rejected.status_code == 422, rejected.text


def test_tool_proxy_contract_matches_schema_and_rejects_identity():
    schema = json.loads(SCHEMA.read_text(encoding="utf-8"))
    Draft202012Validator.check_schema(schema)
    validator = Draft202012Validator(schema)

    request = ToolRequest(request_id="req-1", tool_name="read_file", arguments={"path": "notes.txt"})
    validator.validate(request.to_dict())
    assert ToolRequest.from_dict(request.to_dict()).to_dict() == request.to_dict()

    response = ToolResponse(request_id="req-1", status="succeeded", result={"content": "x"}, duration_ms=12)
    validator.validate(response.to_dict())

    failure = ToolResponse(
        request_id="req-2", status="timed_out",
        error=ToolError(code="tool.timeout", message="timed out", retryable=True),
    )
    validator.validate(failure.to_dict())

    forged = request.to_dict() | {"tenant_id": "other-tenant"}
    with pytest.raises(ToolProxyContractError):
        ToolRequest.from_dict(forged)
    with pytest.raises(ToolProxyContractError):
        ToolResponse.from_dict({
            "type": "tool_response", "protocol": "ipx-tool-proxy-v1",
            "request_id": "req-1", "status": "succeeded", "allowed_tools": ["shell"],
        })
    with pytest.raises(ToolProxyContractError):
        ToolResponse.from_dict({
            "type": "tool_response", "protocol": "ipx-tool-proxy-v1",
            "request_id": "req-1", "status": "failed",
        })


def test_openapi_and_typescript_contracts_are_consistent():
    from scripts.export_openapi import TARGET, render

    assert TARGET.read_text(encoding="utf-8") == render()
    typescript = (ROOT / "contracts/openapi/ipx-api.d.ts").read_text(encoding="utf-8")
    assert "declared_capabilities" in typescript
