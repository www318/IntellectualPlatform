from __future__ import annotations

from typing import Any, Mapping

import pytest

from packages.agent_model import ExecutionLedger
from packages.policy_core import PolicyEngine, Principal
from services.tool_runtime import (
    ApprovalRequired,
    GovernedToolRuntime,
    Mount,
    ToolContract,
    ToolDenied,
    plan_execution,
)

SCHEMA = {"type": "object", "properties": {"amount": {"type": "number"}},
          "additionalProperties": False}


def read_contract() -> ToolContract:
    return ToolContract(name="knowledge.search", input_schema=SCHEMA)


def write_contract() -> ToolContract:
    return ToolContract(name="erp.update", input_schema=SCHEMA, side_effects=True,
                        risk_level=2, timeout_seconds=15.0, max_memory_mb=128)


class StubExecutor:
    def __init__(self, output: Any = None, error: Exception | None = None) -> None:
        self.output = {"ok": True} if output is None else output
        self.error = error
        self.calls: list[dict[str, Any]] = []

    def execute(self, contract: ToolContract, arguments: Mapping[str, Any], policy) -> Any:
        self.calls.append({"contract": contract.name, "arguments": dict(arguments),
                           "backend": policy.backend})
        if self.error is not None:
            raise self.error
        return self.output


def runtime(executor: StubExecutor, *, grants: set[str] | None = None) -> GovernedToolRuntime:
    policy = PolicyEngine(role_grants={"operator": grants or {"tool:read", "tool:execute"}})
    return GovernedToolRuntime(policy=policy, ledger=ExecutionLedger(), executor=executor)


def user(**overrides) -> Principal:
    values = dict(id="user-1", kind="user", tenant_id="tenant-1",
                  roles=frozenset({"operator"}))
    values.update(overrides)
    return Principal(**values)


def tool() -> Principal:
    return Principal(id="tool-1", kind="tool", tenant_id="tenant-1",
                     permissions=frozenset({"tool:read", "tool:execute"}))


def test_contract_rejects_unsafe_schemas_networks_and_mounts():
    with pytest.raises(ValueError, match="additionalProperties"):
        ToolContract(name="erp.update", input_schema={"type": "object", "properties": {}})
    with pytest.raises(ValueError, match="allowed_hosts"):
        ToolContract(name="erp.update", input_schema=SCHEMA, network="egress_allowlist")
    with pytest.raises(ValueError, match="invalid allowed host"):
        ToolContract(name="erp.update", input_schema=SCHEMA, network="egress_allowlist",
                     allowed_hosts=("*",))
    with pytest.raises(ValueError, match="host state"):
        ToolContract(name="erp.update", input_schema=SCHEMA, mounts=(Mount("/etc/passwd"),))
    with pytest.raises(ValueError, match="lower-case"):
        ToolContract(name="ERP.Update", input_schema=SCHEMA)
    with pytest.raises(ValueError, match="max_memory_mb"):
        ToolContract(name="erp.update", input_schema=SCHEMA, max_memory_mb=8)


def test_plan_execution_maps_contract_to_isolation():
    policy = plan_execution(write_contract())
    assert policy.backend == "oci" and policy.read_only_root
    assert policy.memory_mb == 128 and policy.cpu_seconds == 30.0
    assert policy.network == "none"

    with pytest.raises(ValueError, match="wasm"):
        plan_execution(ToolContract(name="erp.update", input_schema=SCHEMA,
                                    network="egress_allowlist", allowed_hosts=("api.example.com",)),
                       backend="wasm")
    with pytest.raises(ValueError, match="never allowed"):
        plan_execution(read_contract(), backend="none")


def test_denied_calls_never_reach_the_executor():
    executor = StubExecutor()
    governed = runtime(executor, grants={"tool:read"})
    with pytest.raises(ToolDenied, match="denied") as error:
        governed.invoke(user=user(), tool=tool(), contract=write_contract(), arguments={"amount": 1})
    assert error.value.reasons == ("user_permission",)
    assert executor.calls == []
    assert governed.audit[-1]["event"] == "tool.denied"


def test_side_effects_require_approval_before_execution():
    executor = StubExecutor()
    governed = runtime(executor)
    with pytest.raises(ApprovalRequired, match="human approval"):
        governed.invoke(user=user(), tool=tool(), contract=write_contract(), arguments={"amount": 1})
    assert executor.calls == []

    result = governed.invoke(user=user(), tool=tool(), contract=write_contract(),
                             arguments={"amount": 1}, approval_token="grant-1")
    assert result.ok and len(executor.calls) == 1


def test_replaying_the_same_call_is_served_from_the_ledger():
    executor = StubExecutor(output={"erp_id": "PO-1"})
    governed = runtime(executor)
    contract = write_contract()

    first = governed.invoke(user=user(), tool=tool(), contract=contract,
                            arguments={"amount": 5}, run_id="run-1", approval_token="grant-1")
    second = governed.invoke(user=user(), tool=tool(), contract=contract,
                             arguments={"amount": 5}, run_id="run-1", approval_token="grant-1")

    assert first.cached is False and second.cached is True
    assert second.output == {"erp_id": "PO-1"}
    assert len(executor.calls) == 1
    assert governed.audit[-1]["event"] == "tool.cached"


def test_executor_failure_is_recorded_and_surfaced():
    executor = StubExecutor(error=RuntimeError("erp timeout"))
    governed = runtime(executor)
    with pytest.raises(RuntimeError, match="erp timeout"):
        governed.invoke(user=user(), tool=tool(), contract=read_contract(), arguments={})

    assert governed.audit[-1]["event"] == "tool.failed"
    assert governed.ledger.unresolved() == []
    entry = next(iter(governed.ledger._entries.values()))
    assert entry.status == "failed"
