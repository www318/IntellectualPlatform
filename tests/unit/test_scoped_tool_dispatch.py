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


@pytest.mark.parametrize("transport,name", [("mcp", "filesystem_write"), ("builtin", "workspace_write")])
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
