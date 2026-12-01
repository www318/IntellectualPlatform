from __future__ import annotations

import pytest

from packages.agent_model import ExecutionLedger
from packages.policy_core import PolicyEngine, Principal
from packages.plugin_runtime import (
    HookSpec,
    PluginManifest,
    PluginPermissionError,
    PluginRuntime,
    PluginValidationError,
)
from services.tool_runtime import (
    ApprovalRequired,
    GovernedToolRuntime,
    ToolContract,
    ToolDenied,
)

SCHEMA = {"type": "object", "properties": {"amount": {"type": "number"}},
          "additionalProperties": False}


def manifest(*, key="acme.cost-guard", permissions=("tool:execute", "tool:read"),
             hooks=(), **overrides):
    values = dict(key=key, name="Cost Guard", version="1.0.0",
                  permissions=permissions, hooks=hooks)
    values.update(overrides)
    return PluginManifest(**values)


def read_contract() -> ToolContract:
    return ToolContract(name="knowledge.search", input_schema=SCHEMA)


def write_contract() -> ToolContract:
    return ToolContract(name="erp.update", input_schema=SCHEMA, side_effects=True,
                        risk_level=2)


def user() -> Principal:
    return Principal(id="user-1", kind="user", tenant_id="tenant-1",
                     roles=frozenset({"operator"}))


def tool() -> Principal:
    return Principal(id="tool-1", kind="tool", tenant_id="tenant-1",
                     permissions=frozenset({"tool:read", "tool:execute"}))


class StubExecutor:
    def __init__(self, output=None, error: Exception | None = None) -> None:
        self.output = {"ok": True} if output is None else output
        self.error = error
        self.calls: list[dict] = []

    def execute(self, contract, arguments, policy):
        self.calls.append({"name": contract.name, "arguments": dict(arguments)})
        if self.error is not None:
            raise self.error
        return self.output


def runtime(*, executor=None, plugins: PluginRuntime | None = None,
            grants: set[str] | None = None) -> GovernedToolRuntime:
    policy = PolicyEngine(role_grants={"operator": grants or {"tool:read", "tool:execute"}})
    return GovernedToolRuntime(policy=policy, ledger=ExecutionLedger(),
                               executor=executor or StubExecutor(), plugins=plugins)


# --- manifest 校验 ---------------------------------------------------------


def test_manifest_rejects_bad_key_version_and_permission():
    with pytest.raises(PluginValidationError, match="key"):
        manifest(key="Bad Key")
    with pytest.raises(PluginValidationError, match="semver"):
        manifest(version="v1")
    with pytest.raises(PluginValidationError, match="permission"):
        manifest(permissions=("not-a-permission",))


def test_hook_deny_requires_execute_permission():
    hook = HookSpec(event="tool.pre_invoke", effect="deny", tool="erp.update")
    with pytest.raises(PluginPermissionError, match="tool:execute"):
        manifest(permissions=("tool:read",), hooks=(hook,))
    # tool:execute 满足 deny 的权限要求
    manifest(permissions=("tool:execute",), hooks=(hook,))


def test_hook_observe_requires_read_permission():
    hook = HookSpec(event="tool.pre_invoke", effect="observe", tool="*")
    with pytest.raises(PluginPermissionError, match="tool:read"):
        manifest(permissions=(), hooks=(hook,))
    manifest(permissions=("tool:read",), hooks=(hook,))


def test_post_invoke_only_observes():
    with pytest.raises(PluginValidationError, match="observe"):
        HookSpec(event="tool.post_invoke", effect="deny", tool="*")


def test_hook_rejects_bad_tool_pattern():
    with pytest.raises(PluginValidationError, match="tool pattern"):
        HookSpec(event="tool.pre_invoke", effect="observe", tool="ERP.UPDATE")


# --- hook 求值 -------------------------------------------------------------


def test_pre_invoke_deny_matches_exact_tool():
    runtime_ = PluginRuntime([
        manifest(hooks=(HookSpec(event="tool.pre_invoke", effect="deny",
                                 tool="erp.update", message="frozen"),)),
    ])
    outcome = runtime_.pre_invoke(tool="erp.update", action="execute", arguments={})
    assert not outcome.allowed
    assert outcome.denials[0].plugin_key == "acme.cost-guard"


def test_pre_invoke_prefix_and_action_matching():
    runtime_ = PluginRuntime([
        manifest(hooks=(HookSpec(event="tool.pre_invoke", effect="observe",
                                 tool="erp.*", action="execute"),)),
    ])
    assert runtime_.pre_invoke(tool="erp.update", action="execute", arguments={}).observations
    assert not runtime_.pre_invoke(tool="erp.update", action="read", arguments={}).observations
    assert not runtime_.pre_invoke(tool="crm.update", action="execute", arguments={}).observations


def test_pre_invoke_params_subset_match():
    runtime_ = PluginRuntime([
        manifest(hooks=(HookSpec(event="tool.pre_invoke", effect="deny", tool="*",
                                 params={"amount": 999999}, message="too large"),)),
    ])
    assert not runtime_.pre_invoke(tool="erp.update", action="execute",
                                   arguments={"amount": 999999, "note": "x"}).allowed
    assert runtime_.pre_invoke(tool="erp.update", action="execute",
                               arguments={"amount": 1}).allowed


def test_pre_invoke_require_approval_obligation():
    runtime_ = PluginRuntime([
        manifest(hooks=(HookSpec(event="tool.pre_invoke", effect="require_approval",
                                 tool="erp.update"),)),
    ])
    outcome = runtime_.pre_invoke(tool="erp.update", action="execute", arguments={})
    assert outcome.allowed
    assert "human_approval_required" in outcome.obligations


def test_post_invoke_records_observations_only():
    runtime_ = PluginRuntime([
        manifest(hooks=(HookSpec(event="tool.post_invoke", effect="observe", tool="*"),)),
    ])
    outcome = runtime_.post_invoke(tool="erp.update", action="execute",
                                   arguments={}, output={"ok": True})
    assert outcome.allowed
    assert outcome.observations[0].tool == "erp.update"


# --- tool runtime 接入 ------------------------------------------------------


def test_runtime_integration_deny_hook_blocks_execution():
    plugins = PluginRuntime([
        manifest(hooks=(HookSpec(event="tool.pre_invoke", effect="deny",
                                 tool="erp.update", message="frozen"),)),
    ])
    executor = StubExecutor()
    governed = runtime(executor=executor, plugins=plugins)
    with pytest.raises(ToolDenied):
        governed.invoke(user=user(), tool=tool(), contract=write_contract(),
                        arguments={"amount": 1}, approval_token="granted")
    assert executor.calls == []


def test_runtime_integration_require_approval_hook():
    plugins = PluginRuntime([
        manifest(hooks=(HookSpec(event="tool.pre_invoke", effect="require_approval",
                                 tool="knowledge.search"),)),
    ])
    governed = runtime(executor=StubExecutor(), plugins=plugins)
    with pytest.raises(ApprovalRequired):
        governed.invoke(user=user(), tool=tool(), contract=read_contract(),
                        arguments={"query": "x"})


def test_runtime_integration_observe_hook_records_audit():
    plugins = PluginRuntime([
        manifest(hooks=(HookSpec(event="tool.pre_invoke", effect="observe", tool="*"),)),
    ])
    executor = StubExecutor()
    governed = runtime(executor=executor, plugins=plugins)
    governed.invoke(user=user(), tool=tool(), contract=read_contract(),
                    arguments={"query": "x"})
    assert any(entry["event"] == "tool.plugin_observed" for entry in governed.audit)
    assert executor.calls


def test_runtime_without_plugins_unchanged():
    governed = runtime(executor=StubExecutor())
    result = governed.invoke(user=user(), tool=tool(), contract=read_contract(),
                             arguments={"query": "x"})
    assert result.ok
    assert not any("plugin" in entry["event"] for entry in governed.audit)
