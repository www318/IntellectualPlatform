"""IPX Agent 的运行状态与预算（文档 §6.2、§6.3）。

三件事必须由可信服务端持有，模型输出无权改写：

1. **身份**：``AgentIdentity`` 只能由服务端构造，没有 from-model 入口；
2. **权限**：随身份一起下发，运行期不可扩权；
3. **预算**：Token、成本、步数、墙钟时间在每次模型/工具调用前扣减。

状态机是显式的：合法迁移写在 ``ALLOWED_TRANSITIONS``，其余一律拒绝。文档要求
状态持久化，所以 ``to_dict`` / ``from_dict`` 必须能无损往返。
"""
from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from datetime import UTC, datetime
from enum import Enum
from typing import Any, Mapping

from ..policy_core.engine import SIDE_EFFECT_ACTIONS


def utcnow() -> datetime:
    return datetime.now(UTC)


class RunStatus(str, Enum):
    PENDING = "PENDING"
    PLANNING = "PLANNING"
    EXECUTING = "EXECUTING"
    WAITING_TOOL = "WAITING_TOOL"
    WAITING_APPROVAL = "WAITING_APPROVAL"
    DELEGATING = "DELEGATING"
    COMPLETED = "COMPLETED"
    FAILED = "FAILED"
    CANCELLED = "CANCELLED"


ALLOWED_TRANSITIONS: dict[RunStatus, frozenset[RunStatus]] = {
    RunStatus.PENDING: frozenset({RunStatus.PLANNING, RunStatus.CANCELLED, RunStatus.FAILED}),
    RunStatus.PLANNING: frozenset({RunStatus.EXECUTING, RunStatus.DELEGATING, RunStatus.COMPLETED,
                                   RunStatus.FAILED, RunStatus.CANCELLED}),
    RunStatus.EXECUTING: frozenset({RunStatus.WAITING_TOOL, RunStatus.WAITING_APPROVAL, RunStatus.DELEGATING,
                                    RunStatus.PLANNING, RunStatus.COMPLETED, RunStatus.FAILED, RunStatus.CANCELLED}),
    RunStatus.WAITING_TOOL: frozenset({RunStatus.EXECUTING, RunStatus.PLANNING, RunStatus.FAILED, RunStatus.CANCELLED}),
    RunStatus.WAITING_APPROVAL: frozenset({RunStatus.EXECUTING, RunStatus.PLANNING, RunStatus.FAILED,
                                           RunStatus.CANCELLED}),
    RunStatus.DELEGATING: frozenset({RunStatus.EXECUTING, RunStatus.PLANNING, RunStatus.FAILED, RunStatus.CANCELLED}),
    RunStatus.COMPLETED: frozenset(),
    RunStatus.FAILED: frozenset(),
    RunStatus.CANCELLED: frozenset(),
}

TERMINAL_STATUSES = frozenset({RunStatus.COMPLETED, RunStatus.FAILED, RunStatus.CANCELLED})


class InvalidTransition(ValueError):
    pass


class BudgetExceeded(RuntimeError):
    def __init__(self, limit: str) -> None:
        super().__init__(f"agent budget exceeded: {limit}")
        self.limit = limit


@dataclass(frozen=True, slots=True)
class AgentIdentity:
    """服务端铸造的运行身份。"""

    agent_id: str
    tenant_id: str
    user_id: str
    definition_version: int = 1
    permissions: frozenset[str] = frozenset()

    def __post_init__(self) -> None:
        for name in ("agent_id", "tenant_id", "user_id"):
            if not getattr(self, name):
                raise ValueError(f"identity requires {name}")
        if self.definition_version < 1:
            raise ValueError("definition_version starts at 1")

    @classmethod
    def from_model_output(cls, *_args, **_kwargs) -> AgentIdentity:  # noqa: N805
        raise PermissionError("agent identity is issued by the trusted control plane, never by the model")


@dataclass
class Budget:
    max_tokens: int = 100_000
    max_cost_usd: float = 5.0
    max_steps: int = 40
    max_wall_clock_seconds: float = 900.0
    tokens_used: int = 0
    cost_used: float = 0.0
    steps_used: int = 0
    started_at: datetime = field(default_factory=utcnow)

    def __post_init__(self) -> None:
        if self.max_tokens < 1 or self.max_steps < 1:
            raise ValueError("token and step budgets must be positive")
        if self.max_cost_usd <= 0 or self.max_wall_clock_seconds <= 0:
            raise ValueError("cost and time budgets must be positive")

    def consume_tokens(self, tokens: int) -> None:
        if tokens < 0:
            raise ValueError("token usage cannot be negative")
        if self.tokens_used + tokens > self.max_tokens:
            raise BudgetExceeded("tokens")
        self.tokens_used += tokens

    def consume_cost(self, cost_usd: float) -> None:
        if cost_usd < 0:
            raise ValueError("cost cannot be negative")
        if self.cost_used + cost_usd > self.max_cost_usd:
            raise BudgetExceeded("cost")
        self.cost_used += cost_usd

    def begin_step(self) -> None:
        if self.steps_used + 1 > self.max_steps:
            raise BudgetExceeded("steps")
        self.steps_used += 1

    def remaining_seconds(self, now: datetime | None = None) -> float:
        elapsed = ((now or utcnow()) - self.started_at).total_seconds()
        return self.max_wall_clock_seconds - elapsed

    def exhausted(self, now: datetime | None = None) -> str | None:
        if self.tokens_used >= self.max_tokens:
            return "tokens"
        if self.cost_used >= self.max_cost_usd:
            return "cost"
        if self.steps_used >= self.max_steps:
            return "steps"
        if self.remaining_seconds(now) <= 0:
            return "wall_clock"
        return None

    def to_dict(self) -> dict[str, Any]:
        return {
            "max_tokens": self.max_tokens,
            "max_cost_usd": self.max_cost_usd,
            "max_steps": self.max_steps,
            "max_wall_clock_seconds": self.max_wall_clock_seconds,
            "tokens_used": self.tokens_used,
            "cost_used": self.cost_used,
            "steps_used": self.steps_used,
            "started_at": self.started_at.isoformat(),
        }


@dataclass
class ToolCall:
    tool: str
    arguments: Mapping[str, Any]
    call_id: str = field(default_factory=lambda: uuid.uuid4().hex)
    idempotency_key: str = ""
    status: str = "pending"
    result: Any = None
    error: str | None = None

    def __post_init__(self) -> None:
        if self.status not in {"pending", "running", "succeeded", "failed", "denied"}:
            raise ValueError(f"unsupported tool call status: {self.status}")
        if not self.idempotency_key:
            self.idempotency_key = self.call_id

    @property
    def side_effecting(self) -> bool:
        return bool(self.arguments.get("side_effects"))

    def to_dict(self) -> dict[str, Any]:
        return {
            "call_id": self.call_id,
            "tool": self.tool,
            "arguments": dict(self.arguments),
            "idempotency_key": self.idempotency_key,
            "status": self.status,
            "result": self.result,
            "error": self.error,
        }


@dataclass
class AgentRunState:
    identity: AgentIdentity
    run_id: str = field(default_factory=lambda: uuid.uuid4().hex)
    status: RunStatus = RunStatus.PENDING
    budget: Budget = field(default_factory=Budget)
    step: int = 0
    tool_calls: dict[str, ToolCall] = field(default_factory=dict)
    events: list[dict[str, Any]] = field(default_factory=list)
    plan: list[dict[str, Any]] = field(default_factory=list)
    result: Any = None
    error: str | None = None
    created_at: datetime = field(default_factory=utcnow)
    updated_at: datetime = field(default_factory=utcnow)

    def transition(self, target: RunStatus, *, reason: str = "", now: datetime | None = None) -> None:
        if target not in ALLOWED_TRANSITIONS[self.status]:
            raise InvalidTransition(f"cannot move from {self.status.value} to {target.value}")
        self._append({"type": "transition", "from": self.status.value, "to": target.value, "reason": reason})
        self.status = target
        self.updated_at = now or utcnow()

    def begin_step(self) -> None:
        if self.status in TERMINAL_STATUSES:
            raise InvalidTransition(f"run {self.run_id} already finished")
        self.budget.begin_step()
        self.step += 1
        self.updated_at = utcnow()

    def record_tool_call(self, call: ToolCall) -> ToolCall:
        if call.call_id in self.tool_calls:
            return self.tool_calls[call.call_id]
        self.tool_calls[call.call_id] = call
        self._append({"type": "tool_call", "call_id": call.call_id, "tool": call.tool})
        return call

    def requires_approval(self, call: ToolCall) -> bool:
        action = str(call.arguments.get("action", ""))
        return call.side_effecting or action in SIDE_EFFECT_ACTIONS

    def _append(self, event: dict[str, Any]) -> None:
        self.events.append({**event, "at": utcnow().isoformat()})

    def to_dict(self) -> dict[str, Any]:
        return {
            "run_id": self.run_id,
            "identity": {
                "agent_id": self.identity.agent_id,
                "tenant_id": self.identity.tenant_id,
                "user_id": self.identity.user_id,
                "definition_version": self.identity.definition_version,
                "permissions": sorted(self.identity.permissions),
            },
            "status": self.status.value,
            "budget": self.budget.to_dict(),
            "step": self.step,
            "plan": list(self.plan),
            "tool_calls": {key: call.to_dict() for key, call in self.tool_calls.items()},
            "events": list(self.events),
            "result": self.result,
            "error": self.error,
            "created_at": self.created_at.isoformat(),
            "updated_at": self.updated_at.isoformat(),
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> AgentRunState:
        identity = AgentIdentity(
            agent_id=data["identity"]["agent_id"],
            tenant_id=data["identity"]["tenant_id"],
            user_id=data["identity"]["user_id"],
            definition_version=int(data["identity"].get("definition_version", 1)),
            permissions=frozenset(data["identity"].get("permissions") or ()),
        )
        budget = Budget(
            max_tokens=int(data["budget"]["max_tokens"]),
            max_cost_usd=float(data["budget"]["max_cost_usd"]),
            max_steps=int(data["budget"]["max_steps"]),
            max_wall_clock_seconds=float(data["budget"]["max_wall_clock_seconds"]),
            tokens_used=int(data["budget"]["tokens_used"]),
            cost_used=float(data["budget"]["cost_used"]),
            steps_used=int(data["budget"]["steps_used"]),
            started_at=datetime.fromisoformat(data["budget"]["started_at"]),
        )
        state = cls(
            identity=identity,
            run_id=data["run_id"],
            status=RunStatus(data["status"]),
            budget=budget,
            step=int(data.get("step", 0)),
            plan=list(data.get("plan") or []),
            result=data.get("result"),
            error=data.get("error"),
            created_at=datetime.fromisoformat(data["created_at"]),
            updated_at=datetime.fromisoformat(data["updated_at"]),
        )
        for key, value in (data.get("tool_calls") or {}).items():
            state.tool_calls[key] = ToolCall(
                tool=value["tool"],
                arguments=dict(value.get("arguments") or {}),
                call_id=value["call_id"],
                idempotency_key=value.get("idempotency_key", ""),
                status=value.get("status", "pending"),
                result=value.get("result"),
                error=value.get("error"),
            )
        state.events = list(data.get("events") or [])
        return state


@dataclass
class LedgerEntry:
    key: str
    run_id: str
    tool: str
    arguments: Mapping[str, Any]
    status: str = "pending"
    result: Any = None
    error: str | None = None
    created_at: datetime = field(default_factory=utcnow)
    updated_at: datetime = field(default_factory=utcnow)


class ExecutionLedger:
    """外部副作用执行账本（文档 §6.3）。

    恢复时必须先查账本：``succeeded`` 直接复用结果，``pending`` 说明上次执行
    结果未知，需要工具侧按幂等键确认，而不是盲目重放。
    """

    def __init__(self) -> None:
        self._entries: dict[str, LedgerEntry] = {}

    def begin(self, key: str, *, run_id: str, tool: str, arguments: Mapping[str, Any]) -> LedgerEntry:
        existing = self._entries.get(key)
        if existing is not None:
            if dict(existing.arguments) != dict(arguments) or existing.tool != tool:
                raise ValueError(f"idempotency key {key} reused with different arguments")
            return existing
        entry = LedgerEntry(key=key, run_id=run_id, tool=tool, arguments=dict(arguments))
        self._entries[key] = entry
        return entry

    def complete(self, key: str, result: Any) -> LedgerEntry:
        entry = self._require(key)
        entry.status, entry.result, entry.updated_at = "succeeded", result, utcnow()
        return entry

    def fail(self, key: str, error: str) -> LedgerEntry:
        entry = self._require(key)
        entry.status, entry.error, entry.updated_at = "failed", error, utcnow()
        return entry

    def unresolved(self) -> list[LedgerEntry]:
        return [entry for entry in self._entries.values() if entry.status == "pending"]

    def _require(self, key: str) -> LedgerEntry:
        entry = self._entries.get(key)
        if entry is None:
            raise KeyError(f"unknown ledger key: {key}")
        return entry
