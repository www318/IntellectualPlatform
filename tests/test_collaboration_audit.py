"""协作审计：两种引擎写同一张表、同一组字段，且 Activity 重试不产生重复行。"""
from __future__ import annotations

import json

from services.team import AgentProfile, CollaborationRun, TaskGraph, TaskSpec
from services.team.workflow import (
    CollaborationSession,
    Command,
    command_audit_event,
    create_audit_event,
)


def _run(tenant: str = "tenant-audit") -> CollaborationRun:
    run = CollaborationRun(objective="审计供应商评估", graph=TaskGraph([
        TaskSpec("collect", "收集资料", frozenset({"research"})),
    ]), tenant_id=tenant)
    run.assign([AgentProfile("agent-1", "Agent", frozenset({"research"}))])
    return run


def test_create_event_matches_the_database_mode_shape():
    run = _run()

    event = create_audit_event(run, "user-1")

    assert event["key"] == "create"
    assert event["action"] == "collaboration.create"
    assert event["actor"] == "user-1"
    assert event["details"] == {"objective": "审计供应商评估", "tasks": 1}


def test_command_events_mirror_the_http_details():
    start = command_audit_event(
        Command("start", command_id="c-start", task_id="collect", actor="user-1"), 1)
    assert start == {
        "key": "c-start",
        "action": "collaboration.task.start",
        "actor": "user-1",
        "details": {"task_id": "collect"},
    }

    failed = command_audit_event(
        Command("fail", command_id="c-fail", task_id="collect", error="boom"), 2)
    assert failed["details"] == {"task_id": "collect", "error": "boom"}
    assert failed["action"] == "collaboration.task.fail"

    reviewed = command_audit_event(
        Command("review", command_id="c-review", verdict="REVISE"), 3)
    assert reviewed["details"] == {"verdict": "REVISE"}
    assert reviewed["action"] == "collaboration.review"


def test_commands_without_an_id_fall_back_to_the_applied_version():
    event = command_audit_event(Command("fail", task_id="collect", error="timeout"), 7)

    assert event["key"] == "version-7"


def test_session_returns_only_the_commands_that_took_effect():
    session = CollaborationSession(_run())
    session.enqueue(Command("start", command_id="c-ok", task_id="collect"))
    session.enqueue(Command("start", command_id="c-missing", task_id="ghost"))

    applied = session.apply_pending()

    assert [command.command_id for command in applied] == ["c-ok"]
    assert session.command_results["c-ok"]["result"] == {
        "task_id": "collect", "status": "RUNNING",
    }
    assert session.command_results["c-missing"] == {
        "ok": False, "kind": "not_found", "message": "unknown task: ghost", "result": None,
    }
    assert session.version == 1


def test_session_audits_every_applied_command_in_order():
    run = _run()
    session = CollaborationSession(run)
    events = [create_audit_event(run, "user-1")]

    def apply(kind: str, **arguments) -> None:
        session.enqueue(Command(kind, command_id=f"c-{len(events)}", **arguments))
        events.extend(command_audit_event(command, session.version)
                      for command in session.apply_pending())

    apply("start", task_id="collect")
    apply("complete", task_id="collect", result={"ok": True})
    apply("review", verdict="REVISE", reviewer="user-1", feedback="缺少违约条款")
    apply("review", verdict="ACCEPT", reviewer="user-1")

    assert [event["action"] for event in events] == [
        "collaboration.create",
        "collaboration.task.start",
        "collaboration.task.complete",
        "collaboration.review",
        "collaboration.review",
    ]
    assert [event["details"] for event in events[1:]] == [
        {"task_id": "collect"},
        {"task_id": "collect"},
        {"verdict": "REVISE"},
        {"verdict": "ACCEPT"},
    ]
    assert run.status.value == "ACCEPTED"
    assert run.terminal is True


def test_retried_activity_writes_one_audit_row_and_one_snapshot():
    from conftest import register_account
    from services.api import database
    from services.team.activities import persist_collaboration_snapshot

    account = register_account("Audit Tenant")
    tenant = account["user"]["tenant_id"]
    user_id = account["user"]["id"]
    run = _run(tenant)

    events = [create_audit_event(run, user_id)]
    first = persist_collaboration_snapshot(tenant, run.to_dict(), 0, events)
    second = persist_collaboration_snapshot(tenant, run.to_dict(), 0, events)

    assert (first, second) == (0, 0)

    db = database.connect(tenant)
    try:
        audits = db.execute(
            "SELECT action,user_id,resource_type,resource_id,details FROM audit_logs "
            "WHERE tenant_id=? AND resource_id=?",
            (tenant, run.run_id),
        ).fetchall()
        snapshots = db.execute(
            "SELECT version FROM collaboration_runs WHERE id=? AND tenant_id=?",
            (run.run_id, tenant),
        ).fetchall()
    finally:
        db.close()

    assert len(audits) == 1
    assert audits[0]["action"] == "collaboration.create"
    assert str(audits[0]["user_id"]) == user_id
    assert audits[0]["resource_type"] == "collaboration_run"
    assert json.loads(audits[0]["details"]) == {"objective": "审计供应商评估", "tasks": 1}
    assert [int(row["version"]) for row in snapshots] == [0]


def test_database_mode_keeps_writing_audit_rows():
    from fastapi.testclient import TestClient

    from conftest import register_account
    from services.api import database
    from services.api.main import app

    account = register_account("Audit API Tenant")
    tenant = account["user"]["tenant_id"]
    headers = {"Authorization": f"Bearer {account['access_token']}"}

    with TestClient(app) as client:
        created = client.post("/api/collaborations", headers=headers, json={
            "objective": "审计端到端",
            "tasks": [{"id": "a", "title": "A", "requires": ["research"]}],
            "agents": [{"id": "agent", "capabilities": ["research"]}],
        })
        assert created.status_code == 201, created.text
        run_id = created.json()["run_id"]
        assert client.post(f"/api/collaborations/{run_id}/tasks/a/start",
                           headers=headers).status_code == 200

    db = database.connect(tenant)
    try:
        rows = db.execute(
            "SELECT action,user_id FROM audit_logs WHERE tenant_id=? AND resource_id=? "
            "ORDER BY created_at",
            (tenant, run_id),
        ).fetchall()
    finally:
        db.close()

    assert [row["action"] for row in rows] == [
        "collaboration.create",
        "collaboration.task.start",
    ]
    assert {str(row["user_id"]) for row in rows} == {account["user"]["id"]}
