"""Tool dispatch must fail closed when a scoped run reaches uninspectable effects."""
from __future__ import annotations

import asyncio

import pytest


class _DB:
    def __init__(self, tool_row):
        self.tool_row = tool_row
        self.statements = []
        self.commits = 0

    def execute(self, sql, _params=()):
        self.statements.append(sql)
        return self

    def fetchone(self):
        if any("FROM tool_definitions" in sql for sql in self.statements[-1:]):
            return self.tool_row
        return None

    def commit(self):
        self.commits += 1


@pytest.mark.parametrize("transport,name", [
    ("mcp", "filesystem_write"),
    ("builtin", "workspace_write"),
    ("device", "computer_click"),
])
def test_scoped_run_blocks_tools_without_worktree_scope_adapter(transport, name):
    from services.agent_runtime.execution import make_executor
    from services.agent_runtime.orchestrator import PlanStep, TransientToolError

    db = _DB({
        "id": "tool-id", "name": name, "transport": transport,
        "server_id": "server-id" if transport == "mcp" else None,
        "risk_level": "LOW", "timeout_ms": 5000,
        "input_schema_json": "{}", "output_schema_json": None,
    })
    executor = make_executor(
        db, "tenant", {"agent_id": "agent", "user_id": "user"}, "secret",
        builtin_handler=lambda *_args, **_kwargs: {"would_execute": True},
        run_id="run", execution_context={
            "requires_worktree": True, "task_id": "task", "device_id": "device",
            "worktree_id": "worktree", "files_scope": {
                "allowed_paths": ["src/**"], "denied_paths": [],
                "read_permissions": True, "write_permissions": True,
                "delete_permissions": False,
            },
        },
    )

    with pytest.raises(TransientToolError) as error:
        asyncio.run(executor(PlanStep("step", name), {}))

    assert error.value.reason == "files_scope_denied"
    assert db.commits == 1
    audit_sql = next(sql for sql in db.statements if "INSERT INTO file_scope_audit" in sql)
    assert "file_scope_audit" in audit_sql


@pytest.mark.parametrize("name", ["browser_task_list", "browser_task_create"])
def test_scoped_device_browser_tools_are_dispatched_without_a_file_scope_adapter(monkeypatch, name):
    """Browser QA must be usable in the Worktree-bound run the fix loop requires."""
    from services.agent_runtime import device_catalog, device_tools
    from services.agent_runtime.execution import make_executor
    from services.agent_runtime.orchestrator import PlanStep

    calls = []

    def fake_device_call(tenant, tool, arguments, timeout_ms, run_id, device_id, route=None, execution_context=None):
        calls.append((tenant, tool, arguments, run_id, device_id, execution_context))
        return {"tasks": []}

    monkeypatch.setattr(device_tools, "call_device_tool", fake_device_call)
    monkeypatch.setattr(device_catalog, "route_for_tool", lambda *_args, **_kwargs: None)
    db = _DB({
        "id": "tool-id", "name": name, "transport": "device", "server_id": None,
        "risk_level": "LOW", "timeout_ms": 5000,
        "input_schema_json": "{}", "output_schema_json": None,
    })
    executor = make_executor(
        db, "tenant", {"agent_id": "agent", "user_id": "user"}, "secret",
        permission_mode="auto", run_id="run", execution_context={
            "requires_worktree": True, "task_id": "task", "device_id": "device",
            "worktree_id": "worktree", "files_scope": {
                "allowed_paths": ["src/**"], "denied_paths": [],
                "read_permissions": True, "write_permissions": True,
                "delete_permissions": False,
            },
        },
    )

    assert asyncio.run(executor(PlanStep("step", name), {})) == {"tasks": []}
    assert calls and calls[0][1] == name
    # The Worktree context still travels with the device call; the browser
    # bridge can use it without treating it as a file operation.
    assert calls[0][-1]["worktree_id"] == "worktree"


def test_scoped_builtin_publish_artifact_is_dispatched_without_a_file_scope_adapter():
    """Browser QA publishes qa-verdict from the Worktree-bound run the fix loop requires."""
    from services.agent_runtime.execution import make_executor
    from services.agent_runtime.orchestrator import PlanStep

    calls = []

    def fake_builtin(name, arguments, db=None):
        calls.append((name, arguments))
        return {"id": "artifact-id", "name": "qa-verdict"}

    db = _DB({
        "id": "tool-id", "name": "publish_artifact", "transport": "builtin",
        "server_id": None, "risk_level": "LOW", "timeout_ms": 5000,
        "input_schema_json": "{}", "output_schema_json": None,
    })
    executor = make_executor(
        db, "tenant", {"agent_id": "agent", "user_id": "user"}, "secret",
        builtin_handler=fake_builtin, permission_mode="auto", run_id="run",
        execution_context={
            "requires_worktree": True, "task_id": "task", "device_id": "device",
            "worktree_id": "worktree", "files_scope": {
                "allowed_paths": ["src/**"], "denied_paths": [],
                "read_permissions": True, "write_permissions": True,
                "delete_permissions": False,
            },
        },
    )

    arguments = {"name": "qa-verdict", "content": "{}"}
    assert asyncio.run(executor(PlanStep("step", "publish_artifact"), arguments)) == {
        "id": "artifact-id", "name": "qa-verdict",
    }
    assert calls == [("publish_artifact", arguments)]
