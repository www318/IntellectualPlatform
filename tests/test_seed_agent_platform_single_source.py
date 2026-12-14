"""P2-8: the default Agent platform is seeded from one source, V153.

``deployments/postgres/migrations/V153__seed_agent_platform_single_source.sql``
owns the complete seed data for a new tenant and exposes it through
``ipx_seed_agent_platform``.  ``database.seed_agent_platform`` is only a wrapper.
These tests pin the fresh-tenant baseline, prove re-seeding is a no-op that never
overwrites administrator edits, and exercise the tenant/role guards of the
SECURITY DEFINER function (including the runtime ``ipx_app`` role).
"""
from __future__ import annotations

import uuid

import pytest

from conftest import register_account, runtime_app_connection

# The 52 tool definitions the old Python seed inserted for every new tenant.
EXPECTED_TOOL_NAMES = frozenset({
    "artifact_list", "artifact_read", "ask_user", "browser_click", "browser_fill", "browser_navigate",
    "browser_read_page", "browser_task_approve", "browser_task_cancel", "browser_task_create",
    "browser_task_get", "browser_task_get_result", "browser_task_list", "browser_task_pause",
    "browser_task_resume", "compare_versions", "computer_click", "computer_focus_app", "computer_key",
    "computer_list_windows", "computer_scroll", "computer_type", "computer_ui_tree", "delegate_to_agent",
    "kg_find_paths", "kg_get_entity", "kg_get_evidence", "kg_get_neighbors", "kg_graph_retrieve",
    "kg_query_relationships", "kg_search_entities", "knowledge_search", "local_apply_patch",
    "local_list_dir", "local_read_file", "local_run_command", "local_search_files", "local_write_file",
    "publish_artifact", "web_browser_extract", "web_browser_fetch", "web_browser_interact",
    "web_browser_navigate", "web_fetch", "web_guidance_retrieve", "web_guidance_search",
    "web_guidance_verify", "web_research", "web_search", "workspace_list", "workspace_read",
    "workspace_write",
})

# The 11 Knowledge Assistant bindings that require approval in the old seed.
EXPECTED_APPROVAL_BINDINGS = frozenset({
    "browser_click", "browser_fill", "browser_navigate", "browser_task_create", "computer_click",
    "computer_focus_app", "computer_key", "computer_scroll", "computer_type", "local_run_command",
    "web_browser_interact",
})

EXPECTED_COUNTS = {
    "agent_definitions": 5,
    "tool_definitions": 52,
    "agent_tool_bindings": 75,
    "skill_definitions": 1,
    "skill_versions": 1,
    "agent_teams": 1,
    "agent_team_members": 2,
}

_TABLES = tuple(EXPECTED_COUNTS)


def _counts(db, tenant_id: str) -> dict[str, int]:
    return {
        table: db.execute(
            f"SELECT count(*) AS n FROM {table} WHERE tenant_id=?", (tenant_id,)
        ).fetchone()["n"]
        for table in _TABLES
    }


def _create_unseeded_tenant(name: str = "Seed Tenant") -> tuple[str, str]:
    """Create only the identity rows; leave the Agent platform unseeded."""
    from services.api import database

    tenant_id, user_id = str(uuid.uuid4()), str(uuid.uuid4())
    db = database.connect()
    try:
        db.execute(
            "INSERT INTO tenants(id,name,slug) VALUES(?,?,?)",
            (tenant_id, name, f"t-{uuid.uuid4().hex[:8]}"),
        )
        db.execute(
            "INSERT INTO users(id,tenant_id,email,display_name,password_hash) VALUES(?,?,?,?,?)",
            (
                user_id, tenant_id, f"user-{uuid.uuid4().hex[:10]}@example.test",
                "Seed User", "not-a-real-hash",
            ),
        )
        db.commit()
    finally:
        db.close()
    return tenant_id, user_id


def test_fresh_tenant_seed_matches_the_old_baseline():
    """Migration V001..V153 + registration seed yields the pre-change rows."""
    from services.api import database

    account = register_account("Seed Baseline Tenant", "Seed Baseline User")
    tenant_id = account["user"]["tenant_id"]
    user_id = account["user"]["id"]

    db = database.connect()
    try:
        assert _counts(db, tenant_id) == EXPECTED_COUNTS

        agents = db.execute(
            "SELECT id, name, description, status, max_steps, system_prompt, is_builtin, created_by "
            "FROM agent_definitions WHERE tenant_id=? ORDER BY name",
            (tenant_id,),
        ).fetchall()
        by_name = {row["name"]: row for row in agents}
        assert set(by_name) == {
            "Browser QA", "Code Explorer", "Knowledge Assistant", "Plan Architect", "Workspace Coder",
        }
        assistant = by_name["Knowledge Assistant"]
        assert assistant["description"] == "Default tenant knowledge assistant"
        assert assistant["status"] == "active"
        assert assistant["max_steps"] == 8
        assert assistant["system_prompt"] == ""
        assert assistant["is_builtin"] is False
        assert assistant["created_by"] == user_id
        assert by_name["Browser QA"]["is_builtin"] is True
        assert by_name["Code Explorer"]["is_builtin"] is True
        assert by_name["Plan Architect"]["is_builtin"] is True
        assert by_name["Workspace Coder"]["is_builtin"] is True

        tools = db.execute(
            "SELECT name, version, transport, risk_level, enabled, execution_mode, source, "
            "timeout_ms, description, input_schema_json FROM tool_definitions WHERE tenant_id=?",
            (tenant_id,),
        ).fetchall()
        assert {row["name"] for row in tools} == EXPECTED_TOOL_NAMES
        assert len(tools) == 52
        for row in tools:
            assert row["version"] == ("1.1.0" if row["name"] == "browser_task_create" else "1.0.0")
            assert row["enabled"] is True
            assert row["execution_mode"] == "REMOTE"
            assert row["source"] == "mcp"
            assert row["timeout_ms"] == 30000
            assert row["description"]
            assert isinstance(row["input_schema_json"], str)
            assert row["input_schema_json"].startswith("{")
        tools_by_name = {row["name"]: row for row in tools}
        assert tools_by_name["web_search"]["transport"] == "builtin"
        assert tools_by_name["web_search"]["risk_level"] == "MEDIUM"
        assert '"query"' in tools_by_name["web_search"]["input_schema_json"]
        assert tools_by_name["browser_task_create"]["transport"] == "device"
        assert tools_by_name["browser_task_create"]["risk_level"] == "MEDIUM"

        bindings = db.execute(
            "SELECT td.name AS tool, td.version AS tool_version, b.enabled, b.requires_approval "
            "FROM agent_tool_bindings b JOIN tool_definitions td ON td.id=b.tool_id "
            "WHERE b.tenant_id=? AND b.agent_id=?",
            (tenant_id, assistant["id"]),
        ).fetchall()
        assert len(bindings) == 41
        assert all(row["enabled"] is True for row in bindings)
        assert {row["tool"] for row in bindings if row["requires_approval"]} == EXPECTED_APPROVAL_BINDINGS
        assert sum(1 for row in bindings if not row["requires_approval"]) == 30
        assert {(row["tool"], row["tool_version"]) for row in bindings if row["tool"] == "browser_task_create"} == {
            ("browser_task_create", "1.1.0"),
        }

        skills = db.execute("SELECT * FROM skill_definitions WHERE tenant_id=?", (tenant_id,)).fetchall()
        assert len(skills) == 1
        skill = skills[0]
        assert skill["name"] == "web-engineering-guidance"
        assert skill["enabled"] is False
        assert skill["version"] == 1
        assert skill["scope"] == "enterprise"
        assert skill["status"] == "published"
        assert skill["source"] == "guidance"
        assert skill["manifest_json"] is None
        assert skill["description"].startswith("前端 Web 工程规范入口")
        assert skill["content"].startswith("# Web Engineering Guidance")
        assert "web_guidance_search" in skill["content"]

        versions = db.execute(
            "SELECT * FROM skill_versions WHERE tenant_id=? AND skill_id=?",
            (tenant_id, skill["id"]),
        ).fetchall()
        assert len(versions) == 1
        version = versions[0]
        assert version["version"] == 1
        assert version["name"] == "web-engineering-guidance"
        assert version["description"] == skill["description"]
        assert version["content"] == skill["content"]
        assert version["enabled"] is False
        assert version["scope"] == "enterprise"
        assert version["status"] == "published"
        assert version["source"] == "guidance"
        assert version["change_note"] == "seed web guidance skill"
        assert version["created_by"] is None
        assert version["required_tools"] == "[]"

        teams = db.execute(
            "SELECT id, name FROM agent_teams WHERE tenant_id=?", (tenant_id,)
        ).fetchall()
        assert [row["name"] for row in teams] == ["Browser QA Fix Loop"]
        members = db.execute(
            "SELECT m.role, m.ordinal, a.name AS agent FROM agent_team_members m "
            "JOIN agent_definitions a ON a.id=m.agent_id "
            "WHERE m.tenant_id=? ORDER BY m.ordinal",
            (tenant_id,),
        ).fetchall()
        assert [(row["role"], row["ordinal"], row["agent"]) for row in members] == [
            ("supervisor", 0, "Browser QA"),
            ("member", 1, "Workspace Coder"),
        ]
    finally:
        db.close()


def test_reseed_is_idempotent_and_preserves_administrator_edits():
    from services.api import database

    account = register_account("Seed Idempotency Tenant", "Seed Idempotency User")
    tenant_id = account["user"]["tenant_id"]
    user_id = account["user"]["id"]

    db = database.connect()
    try:
        database.set_tenant_context(db, tenant_id)
        assistant_id = database.seed_agent_platform(db, tenant_id, user_id)
        db.commit()
        baseline = _counts(db, tenant_id)

        # Several startup-style re-seeds: same agent, same rows, no duplicates.
        for _ in range(3):
            assert database.seed_agent_platform(db, tenant_id, user_id) == assistant_id
            db.commit()
        assert _counts(db, tenant_id) == baseline

        tool_ids = {
            row["name"]: row["id"]
            for row in db.execute(
                "SELECT id, name FROM tool_definitions WHERE tenant_id=?", (tenant_id,)
            ).fetchall()
        }
        # Administrator edits that a re-seed must never overwrite or undo.
        db.execute(
            "UPDATE tool_definitions SET description=? WHERE tenant_id=? AND name='web_search'",
            ("administrator edited description", tenant_id),
        )
        db.execute(
            "UPDATE agent_tool_bindings SET requires_approval=TRUE "
            "WHERE tenant_id=? AND agent_id=? AND tool_id=?",
            (tenant_id, assistant_id, tool_ids["web_fetch"]),
        )
        db.execute(
            "DELETE FROM agent_tool_bindings WHERE tenant_id=? AND agent_id=? AND tool_id=?",
            (tenant_id, assistant_id, tool_ids["ask_user"]),
        )
        # skill_versions is append-only (a new version is a new row), so only the
        # editable skill definition content is changed here.
        db.execute(
            "UPDATE skill_definitions SET content=? WHERE tenant_id=? AND name='web-engineering-guidance'",
            ("administrator custom skill body", tenant_id),
        )
        db.commit()
        edited = _counts(db, tenant_id)
        assert edited["agent_tool_bindings"] == baseline["agent_tool_bindings"] - 1

        assert database.seed_agent_platform(db, tenant_id, user_id) == assistant_id
        db.commit()

        assert _counts(db, tenant_id) == edited
        assert db.execute(
            "SELECT description FROM tool_definitions WHERE tenant_id=? AND name='web_search'",
            (tenant_id,),
        ).fetchone()["description"] == "administrator edited description"
        web_fetch = db.execute(
            "SELECT requires_approval FROM agent_tool_bindings "
            "WHERE tenant_id=? AND agent_id=? AND tool_id=?",
            (tenant_id, assistant_id, tool_ids["web_fetch"]),
        ).fetchone()
        assert web_fetch["requires_approval"] is True
        assert db.execute(
            "SELECT count(*) AS n FROM agent_tool_bindings "
            "WHERE tenant_id=? AND agent_id=? AND tool_id=?",
            (tenant_id, assistant_id, tool_ids["ask_user"]),
        ).fetchone()["n"] == 0
        skill = db.execute(
            "SELECT content FROM skill_definitions WHERE tenant_id=? AND name='web-engineering-guidance'",
            (tenant_id,),
        ).fetchone()
        assert skill["content"] == "administrator custom skill body"
        # The immutable seed version row is still the only version: the no-op
        # re-seed neither rewrites it nor appends another one.
        versions = db.execute(
            "SELECT version, content FROM skill_versions WHERE tenant_id=?", (tenant_id,)
        ).fetchall()
        assert len(versions) == 1
        assert versions[0]["version"] == 1
        assert versions[0]["content"].startswith("# Web Engineering Guidance")
    finally:
        db.close()


def test_superuser_seed_without_tenant_context_still_works():
    """Legacy callers (test fixtures, scripts) seed through a superuser connection."""
    from services.api import database

    tenant_id, user_id = _create_unseeded_tenant("Seed Superuser Tenant")
    db = database.connect()
    try:
        assistant_id = database.seed_agent_platform(db, tenant_id, user_id)
        db.commit()
    finally:
        db.close()
    assert isinstance(assistant_id, str)

    check = database.connect()
    try:
        assert _counts(check, tenant_id) == EXPECTED_COUNTS
    finally:
        check.close()


def test_tenant_context_mismatch_and_foreign_user_are_rejected():
    from services.api import database

    first = register_account("Seed Guard Tenant A", "Seed Guard User A")
    second = register_account("Seed Guard Tenant B", "Seed Guard User B")
    tenant_a, user_a = first["user"]["tenant_id"], first["user"]["id"]
    tenant_b, user_b = second["user"]["tenant_id"], second["user"]["id"]

    db = database.connect()
    try:
        database.set_tenant_context(db, tenant_a)
        with pytest.raises(Exception) as mismatch:
            database.seed_agent_platform(db, tenant_b, user_b)
        assert mismatch.value.sqlstate == "42501"
        db.rollback()

        # Wrong-tenant user: context matches the tenant, but the user is foreign.
        with pytest.raises(Exception) as foreign_user:
            database.seed_agent_platform(db, tenant_a, user_b)
        assert foreign_user.value.sqlstate == "42501"
        db.rollback()
    finally:
        try:
            db.rollback()
        except Exception:
            pass
        db.close()

    # A foreign user never silently becomes created_by, and tenant B is untouched.
    check = database.connect()
    try:
        assert _counts(check, tenant_a) == EXPECTED_COUNTS
        assert check.execute(
            "SELECT count(*) AS n FROM agent_definitions WHERE tenant_id=? AND created_by=?",
            (tenant_a, user_b),
        ).fetchone()["n"] == 0
        assert _counts(check, tenant_b) == EXPECTED_COUNTS
    finally:
        check.close()


def test_runtime_role_requires_tenant_context_and_can_execute_with_it():
    from services.api import database

    tenant_id, user_id = _create_unseeded_tenant("Seed Runtime Role Tenant")

    # ipx_app (via SET ROLE, like the suite's runtime connections) cannot seed
    # without app.tenant_id: the function runs rows as its owner, so this guard
    # is what stops a missing/leaked context from crossing tenants.
    runtime = runtime_app_connection()
    try:
        with pytest.raises(Exception) as no_context:
            database.seed_agent_platform(runtime, tenant_id, user_id)
        assert no_context.value.sqlstate == "42501"
    finally:
        try:
            runtime.rollback()
        except Exception:
            pass
        runtime.close()

    check = database.connect()
    try:
        assert _counts(check, tenant_id)["agent_definitions"] == 0
    finally:
        check.close()

    # With the tenant context set, ipx_app can execute the SECURITY DEFINER
    # function (EXECUTE grant) and gets the full baseline.
    runtime = runtime_app_connection()
    try:
        database.set_tenant_context(runtime, tenant_id)
        assistant_id = database.seed_agent_platform(runtime, tenant_id, user_id)
        runtime.commit()
    finally:
        runtime.close()
    assert isinstance(assistant_id, str)

    check = database.connect()
    try:
        assert _counts(check, tenant_id) == EXPECTED_COUNTS
    finally:
        check.close()


def test_existing_tenant_with_custom_row_is_not_modified_when_platform_exists():
    """A tenant that already has a Knowledge Assistant is a pure no-op."""
    from services.api import database

    account = register_account("Seed Existing Tenant", "Seed Existing User")
    tenant_id = account["user"]["tenant_id"]
    user_id = account["user"]["id"]

    db = database.connect()
    try:
        database.set_tenant_context(db, tenant_id)
        # A custom tool added by the tenant before a re-seed must survive.
        db.execute(
            "INSERT INTO tool_definitions(id,tenant_id,name,version,description,input_schema_json,"
            "transport,risk_level) VALUES(?,?,'custom_tool','1.0.0','custom','{}'::jsonb,'builtin','LOW')",
            (str(uuid.uuid4()), tenant_id),
        )
        db.commit()
        before = _counts(db, tenant_id)
        assert database.seed_agent_platform(db, tenant_id, user_id)
        db.commit()
        assert _counts(db, tenant_id) == before
        assert before["tool_definitions"] == EXPECTED_COUNTS["tool_definitions"] + 1
        assert db.execute(
            "SELECT count(*) AS n FROM tool_definitions WHERE tenant_id=? AND name='custom_tool'",
            (tenant_id,),
        ).fetchone()["n"] == 1
    finally:
        db.close()
