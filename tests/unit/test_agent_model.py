from __future__ import annotations

from datetime import timedelta

import pytest

from packages.agent_model import (
    AgentIdentity,
    AgentRunState,
    Budget,
    BudgetExceeded,
    ExecutionLedger,
    InvalidTransition,
    RunStatus,
    ToolCall,
)


def identity() -> AgentIdentity:
    return AgentIdentity(agent_id="agent-1", tenant_id="tenant-1", user_id="user-1",
                         permissions=frozenset({"document:read"}))


def test_state_machine_rejects_illegal_moves_and_freezes_terminal_states():
    state = AgentRunState(identity=identity())
    state.transition(RunStatus.PLANNING)
    state.transition(RunStatus.EXECUTING)
    state.transition(RunStatus.WAITING_APPROVAL)
    state.transition(RunStatus.EXECUTING)
    state.transition(RunStatus.COMPLETED)
    assert state.status is RunStatus.COMPLETED

    with pytest.raises(InvalidTransition):
        state.transition(RunStatus.EXECUTING)

    fresh = AgentRunState(identity=identity())
    with pytest.raises(InvalidTransition):
        fresh.transition(RunStatus.WAITING_TOOL)


def test_identity_cannot_be_claimed_by_model_output():
    with pytest.raises(PermissionError):
        AgentIdentity.from_model_output({"agent_id": "ghost"})
    with pytest.raises(ValueError, match="definition_version"):
        AgentIdentity(agent_id="a", tenant_id="t", user_id="u", definition_version=0)


def test_budget_blocks_before_overspending():
    budget = Budget(max_tokens=10, max_cost_usd=0.5, max_steps=1, max_wall_clock_seconds=60)
    budget.consume_tokens(10)
    with pytest.raises(BudgetExceeded):
        budget.consume_tokens(1)
    with pytest.raises(BudgetExceeded):
        budget.consume_cost(0.6)
    budget.begin_step()
    with pytest.raises(BudgetExceeded, match="steps"):
        budget.begin_step()
    assert budget.exhausted() == "tokens"
    assert budget.remaining_seconds(budget.started_at + timedelta(seconds=10)) == 50


def test_run_state_round_trip_preserves_checkpoint():
    state = AgentRunState(identity=identity())
    state.transition(RunStatus.PLANNING)
    call = ToolCall(tool="knowledge_search", arguments={"query": "合同"})
    state.record_tool_call(call)
    state.budget.consume_tokens(120)
    state.begin_step()

    restored = AgentRunState.from_dict(state.to_dict())
    assert restored.run_id == state.run_id
    assert restored.status is RunStatus.PLANNING
    assert restored.step == 1
    assert restored.budget.tokens_used == 120
    assert restored.tool_calls[call.call_id].tool == "knowledge_search"
    assert restored.identity.permissions == frozenset({"document:read"})


def test_side_effecting_calls_require_approval():
    state = AgentRunState(identity=identity())
    assert state.requires_approval(ToolCall(tool="erp.update", arguments={"action": "write"}))
    assert state.requires_approval(ToolCall(tool="erp.update", arguments={"side_effects": True}))
    assert not state.requires_approval(ToolCall(tool="knowledge_search", arguments={"action": "read"}))


def test_execution_ledger_dedupes_and_tracks_unresolved_work():
    ledger = ExecutionLedger()
    entry = ledger.begin("key-1", run_id="run-1", tool="erp.update", arguments={"amount": 10})
    assert ledger.begin("key-1", run_id="run-1", tool="erp.update", arguments={"amount": 10}) is entry
    with pytest.raises(ValueError, match="different arguments"):
        ledger.begin("key-1", run_id="run-1", tool="erp.update", arguments={"amount": 99})

    assert ledger.unresolved() == [entry]
    ledger.complete("key-1", {"ok": True})
    assert ledger.unresolved() == []
    assert ledger._entries["key-1"].status == "succeeded"
