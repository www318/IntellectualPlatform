"""A parked device write must resume against the run's verified Worktree."""
from __future__ import annotations

import asyncio
import json
import uuid
from datetime import UTC, datetime, timedelta

from conftest import register_account


def _setup_worktree_run(client, account):
    from services.api.database import connect

    tenant = account["user"]["tenant_id"]
    user = account["user"]["id"]
    headers = {"Authorization": f"Bearer {account['access_token']}"}
    project = client.post(
        "/api/projects", headers=headers,
        json={"name": "Approval worktree", "slug": f"approval-{uuid.uuid4().hex[:8]}", "description": ""},
    )
    assert project.status_code == 201, project.text
    project_id = project.json()["id"]
    repository = client.put(
        f"/api/projects/{project_id}/repository", headers=headers,
        json={
            "provider": "local_git",
            "repository_url": "https://github.com/example/counter",
            "repository_identity": "github.com/example/counter",
            "default_branch": "main",
        },
    )
    assert repository.status_code == 200, repository.text
    device_id = str(uuid.uuid4())
    db = connect(tenant)
    try:
        db.execute(
            "INSERT INTO devices(id,tenant_id,name,status,workspace,fingerprint,created_by) "
            "VALUES(?,?,?,'active',?,'',?)",
            (device_id, tenant, "Approval test device", "/tmp/ipx-approval", user),
        )
        db.commit()
    finally:
        db.close()
    workspace = client.post(
        f"/api/projects/{project_id}/workspaces", headers=headers,
        json={
            "device_id": device_id,
            "local_path": "/tmp/ipx-approval/repo",
            "git_root": "/tmp/ipx-approval/repo",
            "branch": "main", "status": "active",
        },
    )
    assert workspace.status_code == 201, workspace.text
    task = client.post(
        "/api/tasks", headers=headers,
        json={
            "project_id": project_id, "title": "Implement scoped change",
            "files_scope": {
                "allowed_paths": ["public/**"], "denied_paths": ["public/*.bak"],
                "read_permissions": True, "write_permissions": True, "delete_permissions": False,
            },
        },
    )
    assert task.status_code == 201, task.text
    bound = client.post(
        f"/api/projects/{project_id}/worktrees", headers=headers,
        json={
            "workspace_id": workspace.json()["id"], "task_id": task.json()["id"],
            "device_id": device_id, "path": "/tmp/ipx-approval/worktrees/counter-1",
            "branch": "ipx/counter-1", "base_commit": "a" * 40,
        },
    )
    assert bound.status_code == 201, bound.text
    worktree_id = bound.json()["id"]
    run_id = str(uuid.uuid4())
    db = connect(tenant)
    try:
        db.execute(
            "INSERT INTO agent_runs(id,tenant_id,user_id,question,status,project_id,task_id,device_id,worktree_id) "
            "VALUES(?,?,?,'implement the counter','running',?,?,?,?)",
            (run_id, tenant, user, project_id, task.json()["id"], device_id, worktree_id),
        )
        db.execute(
            "UPDATE agent_worktrees SET status='reserved',assigned_run_id=?,updated_at=now() "
            "WHERE tenant_id=? AND id=?",
            (run_id, tenant, worktree_id),
        )
        db.commit()
    finally:
        db.close()
    return {
        "tenant": tenant, "user": user, "project_id": project_id,
        "task_id": task.json()["id"], "device_id": device_id,
        "worktree_id": worktree_id, "run_id": run_id,
    }


def test_approved_device_context_is_resolved_from_the_run_worktree():
    from fastapi.testclient import TestClient
    from services.api.database import connect
    from services.api.main import app
    from services.approval_workflow.activities import _approved_device_context

    with TestClient(app) as client:
        account = register_account(tenant_name="Approval Context", email=f"ctx-{uuid.uuid4().hex[:8]}@example.test")
        ids = _setup_worktree_run(client, account)
    db = connect(ids["tenant"])
    try:
        context = _approved_device_context(db, {"tenant_id": ids["tenant"], "run_id": ids["run_id"]})
        assert context is not None
        assert context["worktree_id"] == ids["worktree_id"]
        assert context["task_id"] == ids["task_id"]
        assert context["device_id"] == ids["device_id"]
        assert context["requires_worktree"] is True
        assert context["files_scope"]["allowed_paths"] == ["public/**"]
        assert context["files_scope"]["write_permissions"] is True
    finally:
        db.close()


def test_approved_device_call_passes_the_worktree_context(monkeypatch):
    from fastapi.testclient import TestClient
    from services.api.database import connect
    from services.api.main import app
    from services.agent_runtime.approval_gate import snapshot_digest
    from services.approval_workflow import activities

    seen: list[dict] = []

    def fake_call(*args, **kwargs):
        seen.append(kwargs)
        return {"path": "public/index.html", "bytes": 8, "backup": "x.bak", "created": False}

    with TestClient(app) as client:
        account = register_account(tenant_name="Approval Device", email=f"dev-{uuid.uuid4().hex[:8]}@example.test")
        ids = _setup_worktree_run(client, account)

    db = connect(ids["tenant"])
    try:
        binding = db.execute(
            "SELECT t.id AS tool_id,b.agent_id FROM tool_definitions t "
            "JOIN agent_tool_bindings b ON b.tool_id=t.id AND b.tenant_id=t.tenant_id "
            "JOIN agent_definitions a ON a.id=b.agent_id AND a.tenant_id=t.tenant_id "
            "WHERE t.tenant_id=? AND t.name='local_write_file' AND t.enabled=TRUE "
            "AND b.enabled=TRUE AND a.status='active' ORDER BY a.name LIMIT 1",
            (ids["tenant"],),
        ).fetchone()
        assert binding is not None, "the seeded platform must bind a device file writer"
        tool_id = binding["tool_id"]
        agent_id = binding["agent_id"]
        arguments = {"path": "public/index.html", "content": "<p>ok</p>"}
        digest = snapshot_digest(ids["tenant"], ids["user"], str(agent_id), str(tool_id), "local_write_file", arguments)
        execution_id, approval_id = str(uuid.uuid4()), str(uuid.uuid4())
        db.execute(
            "INSERT INTO agent_run_steps(id,tenant_id,run_id,step_index,step_id,tool_name,status,arguments_json) "
            "VALUES(?,?,?,1,'step1','local_write_file','waiting_approval',?)",
            (str(uuid.uuid4()), ids["tenant"], ids["run_id"], json.dumps(arguments)),
        )
        db.execute(
            "INSERT INTO tool_executions(id,tenant_id,agent_id,tool_id,requested_by,run_id,step_id,tool_name,status,arguments_json) "
            "VALUES(?,?,?,?,?,?,'step1','local_write_file','waiting_approval',?)",
            (execution_id, ids["tenant"], agent_id, tool_id, ids["user"], ids["run_id"], json.dumps(arguments)),
        )
        db.execute(
            "INSERT INTO tool_approvals(id,tenant_id,execution_id,requested_by,approver_user_id,expires_at,arguments_sha256) "
            "VALUES(?,?,?,?,?,?,?)",
            (approval_id, ids["tenant"], execution_id, ids["user"], ids["user"],
             (datetime.now(UTC) + timedelta(hours=1)).isoformat(), digest),
        )
        db.commit()
    finally:
        db.close()

    monkeypatch.setattr(
        "services.agent_runtime.device_catalog.route_for_tool",
        lambda db, tenant, tid: None,
    )
    monkeypatch.setattr("services.agent_runtime.device_tools.call_device_tool", fake_call)
    monkeypatch.setattr("services.agent_runtime.changes.record_device_result", lambda *a, **k: None)
    request = {
        "approval_id": approval_id, "tenant_id": ids["tenant"],
        "execution_id": execution_id, "arguments_sha256": digest,
    }
    assert asyncio.run(activities.finish_approval(request, "APPROVED", ids["user"])) == "COMPLETED"
    assert len(seen) == 1
    assert seen[0]["device_id"] == ids["device_id"], "a worktree local_* call must not fall back to gateway pick"
    context = seen[0]["execution_context"]
    assert context is not None
    assert context["worktree_id"] == ids["worktree_id"]
    assert context["device_id"] == ids["device_id"]
    assert context["task_id"] == ids["task_id"]
    assert context["files_scope"]["allowed_paths"] == ["public/**"]
