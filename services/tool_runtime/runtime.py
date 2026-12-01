"""IPX Tools 受控执行入口（文档 §8、§11.3）。

Tool Selection → MCP Registry → Binding → Schema 校验 → Guard → 执行账本
→ Runtime → 输出校验 → 审计。

这里的顺序是硬性的：先去 Guard 判定，再查账本判断是否已执行过，最后才允许
进入沙箱。任何「先执行再补审批」的写法都会让审批失去意义。
"""
from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field
from typing import Any, Mapping, Protocol

from packages.agent_model import ExecutionLedger
from packages.plugin_runtime import PluginRuntime
from packages.policy_core import PolicyEngine, Principal, Resource

from .contract import SandboxPolicy, ToolContract, plan_execution


class ToolDenied(PermissionError):
    def __init__(self, tool: str, reasons: tuple[str, ...]) -> None:
        super().__init__(f"tool {tool} denied: {', '.join(reasons) or 'policy'}")
        self.reasons = reasons


class ApprovalRequired(RuntimeError):
    def __init__(self, tool: str, obligations: tuple[str, ...]) -> None:
        super().__init__(f"tool {tool} requires human approval: {', '.join(obligations)}")
        self.obligations = obligations


@dataclass(frozen=True, slots=True)
class ToolResult:
    ok: bool
    output: Any
    idempotency_key: str
    cached: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {"ok": self.ok, "output": self.output,
                "idempotency_key": self.idempotency_key, "cached": self.cached}


class ToolExecutor(Protocol):
    def execute(self, contract: ToolContract, arguments: Mapping[str, Any],
                policy: SandboxPolicy) -> Any: ...


def idempotency_key(run_id: str, contract: ToolContract, arguments: Mapping[str, Any]) -> str:
    payload = json.dumps(dict(arguments), sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    digest = hashlib.sha256(payload.encode()).hexdigest()[:24]
    return f"{run_id or 'adhoc'}:{contract.name}:{digest}"


@dataclass
class GovernedToolRuntime:
    policy: PolicyEngine
    ledger: ExecutionLedger
    executor: ToolExecutor
    audit: list[dict[str, Any]] = field(default_factory=list)
    backend: str = "oci"
    plugins: PluginRuntime | None = None

    def invoke(self, *, user: Principal, tool: Principal, contract: ToolContract,
               arguments: Mapping[str, Any], agent: Principal | None = None,
               run_id: str = "", approval_token: str | None = None) -> ToolResult:
        action = "execute" if contract.side_effects else "read"
        resource = Resource(
            id=f"tool:{contract.name}",
            tenant_id=user.tenant_id,
            kind="tool",
            risk_level=contract.risk_level,
            attributes={"side_effects": contract.side_effects},
        )
        decision = self.policy.decide(
            user=user, resource=resource, action=action, agent=agent, tool=tool,
            context={"tool_id": tool.id, "channel": "tool-runtime",
                     "approval_token": approval_token or ""},
        )
        if not decision.allowed:
            self._record("tool.denied", contract, user, run_id, decision.reasons)
            raise ToolDenied(contract.name, decision.reasons)
        if "human_approval_required" in decision.obligations:
            self._record("tool.approval_required", contract, user, run_id, decision.obligations)
            raise ApprovalRequired(contract.name, decision.obligations)

        # Plugin L1：先让声明式 hook 有机会拒绝或升级审批，再进入执行账本。
        self._run_pre_hooks(contract, user, run_id, action, arguments)

        key = idempotency_key(run_id, contract, arguments)
        entry = self.ledger.begin(key, run_id=run_id or "adhoc", tool=contract.name,
                                  arguments=arguments)
        if entry.status == "succeeded":
            self._record("tool.cached", contract, user, run_id, ("idempotent_replay",))
            return ToolResult(ok=True, output=entry.result, idempotency_key=key, cached=True)

        sandbox = plan_execution(contract, backend=self.backend)
        try:
            output = self.executor.execute(contract, dict(arguments), sandbox)
        except Exception as error:  # noqa: BLE001 - 失败必须落账本，不能静默
            self.ledger.fail(key, f"{type(error).__name__}: {error}")
            self._record("tool.failed", contract, user, run_id, (type(error).__name__,))
            raise
        self._run_post_hooks(contract, user, run_id, action, arguments, output)
        self.ledger.complete(key, output)
        self._record("tool.executed", contract, user, run_id, ())
        return ToolResult(ok=True, output=output, idempotency_key=key)

    def _run_pre_hooks(self, contract: ToolContract, user: Principal, run_id: str,
                       action: str, arguments: Mapping[str, Any]) -> None:
        if self.plugins is None:
            return
        outcome = self.plugins.pre_invoke(tool=contract.name, action=action, arguments=arguments)
        if not outcome.allowed:
            reasons = tuple(denial.message or denial.plugin_key for denial in outcome.denials)
            self._record("tool.plugin_denied", contract, user, run_id, reasons)
            raise ToolDenied(contract.name, reasons)
        if "human_approval_required" in outcome.obligations:
            self._record("tool.plugin_approval_required", contract, user, run_id, outcome.obligations)
            raise ApprovalRequired(contract.name, outcome.obligations)
        for observation in outcome.observations:
            self._record("tool.plugin_observed", contract, user, run_id,
                         (f"{observation.plugin_key}: {observation.message}".strip(": "),))

    def _run_post_hooks(self, contract: ToolContract, user: Principal, run_id: str,
                        action: str, arguments: Mapping[str, Any], output: Any) -> None:
        if self.plugins is None:
            return
        outcome = self.plugins.post_invoke(tool=contract.name, action=action,
                                           arguments=arguments, output=output)
        for observation in outcome.observations:
            self._record("tool.plugin_observed", contract, user, run_id,
                         (f"{observation.plugin_key}: {observation.message}".strip(": "),))

    def _record(self, event: str, contract: ToolContract, user: Principal,
                run_id: str, reasons: tuple[str, ...]) -> None:
        from packages.event_core import utcnow

        self.audit.append({
            "event": event,
            "tool": contract.name,
            "tenant_id": user.tenant_id,
            "user_id": user.id,
            "run_id": run_id,
            "reasons": list(reasons),
            "at": utcnow().isoformat(),
        })
