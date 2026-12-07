"""E2E-04a：项目 ↔ 代码仓库 ↔ 设备工作区绑定。

这些用例只覆盖绑定契约与归属校验，不启动 Agent 运行：
* 一个项目只能有一个仓库身份，但可以有多个设备工作区；
* 仓库与工作区的所有读取/写入都按 tenant + project 逐级过滤；
* 设备路径必须是绝对路径、不能含 `..`，且 local_path 必须位于 git_root 内；
* 运行索引行能够记录项目解析出的 repository / workspace。
"""
from __future__ import annotations

import uuid


def test_task_inherits_project_and_rejects_mismatches():
    from fastapi import HTTPException
    from services.api.project_context import resolve_task_project_id

    class DB:
        def __init__(self, project_id):
            self.project_id = project_id

        def execute(self, _sql, _params):
            return self

        def fetchone(self):
            return {"id": "task-1", "project_id": self.project_id}

    assert resolve_task_project_id(DB("project-1"), "tenant-1", "task-1", None) == "project-1"
    assert resolve_task_project_id(DB("project-1"), "tenant-1", "task-1", "project-1") == "project-1"
    try:
        resolve_task_project_id(DB("project-1"), "tenant-1", "task-1", "project-2")
    except HTTPException as error:
        assert error.status_code == 422
    else:
        raise AssertionError("a task must not run under a different project")

GIT_ROOT = "/Users/audit/IntellectualPlatform"
LOCAL_PATH = f"{GIT_ROOT}/desktop"


def test_repository_url_identity_strips_credentials_and_transport():
    from services.api.routers.projects import _normalise_repository_url

    https_url, https_identity = _normalise_repository_url(
        "https://build-user:secret-token@GitHub.com/www318/IntellectualPlatform.git"
    )
    ssh_url, ssh_identity = _normalise_repository_url(
        "git@github.com:www318/IntellectualPlatform.git"
    )
    assert https_url == "https://github.com/www318/IntellectualPlatform"
    assert "secret-token" not in https_url
    assert https_identity == ssh_identity == "github.com/www318/IntellectualPlatform"
    assert ssh_url == "ssh://github.com/www318/IntellectualPlatform"


def _account(name: str, email: str) -> dict:
    from conftest import register_account

    return register_account(tenant_name=name, name="Repo User", email=email)


def _bearer(account: dict) -> dict:
    return {"Authorization": f"Bearer {account['access_token']}"}


def _registered_device(account: dict) -> str:
    from services.api.database import connect

    device_id = str(uuid.uuid4())
    db = connect(account["user"]["tenant_id"])
    try:
        db.execute(
            "INSERT INTO devices(id,tenant_id,name,status,workspace,fingerprint,created_by) "
            "VALUES(?,?,?,'active',?,'',?)",
            (device_id, account["user"]["tenant_id"], "Test Device", GIT_ROOT, account["user"]["id"]),
        )
        db.commit()
    finally:
        db.close()
    return device_id


def _project(client, account: dict, slug: str = "ipx") -> str:
    response = client.post(
        "/api/projects",
        headers=_bearer(account),
        json={"name": slug, "slug": slug, "description": ""},
    )
    assert response.status_code == 201, response.text
    return response.json()["id"]


def _bind_repository(client, account: dict, project_id: str) -> dict:
    response = client.put(
        f"/api/projects/{project_id}/repository",
        headers=_bearer(account),
        json={
            "provider": "local_git",
            "repository_url": "https://github.com/www318/IntellectualPlatform",
            "repository_identity": "github.com/www318/IntellectualPlatform",
            "default_branch": "main",
        },
    )
    assert response.status_code == 200, response.text
    return response.json()


def test_repository_and_workspace_roundtrip():
    from fastapi.testclient import TestClient
    from services.api.main import app

    with TestClient(app) as client:
        account = _account("Repo Tenant", "repo@example.test")
        bearer = _bearer(account)
        project_id = _project(client, account)
        repository = _bind_repository(client, account, project_id)
        device_id = _registered_device(account)
        assert repository["default_branch"] == "main"

        fetched = client.get(f"/api/projects/{project_id}/repository", headers=bearer)
        assert fetched.status_code == 200
        assert fetched.json()["repository_identity"] == repository["repository_identity"]

        bound = client.post(
            f"/api/projects/{project_id}/workspaces",
            headers=bearer,
            json={
                "device_id": device_id,
                "local_path": LOCAL_PATH,
                "git_root": GIT_ROOT,
                "branch": "main",
                "status": "active",
            },
        )
        assert bound.status_code == 201, bound.text
        workspace_id = bound.json()["id"]

        listed = client.get(f"/api/projects/{project_id}/workspaces", headers=bearer)
        assert listed.status_code == 200
        assert [item["id"] for item in listed.json()] == [workspace_id]

        verified = client.patch(
            f"/api/projects/{project_id}/workspaces/{workspace_id}",
            headers=bearer,
            json={"branch": "feature/e2e", "status": "dirty"},
        )
        assert verified.status_code == 200, verified.text
        assert verified.json()["branch"] == "feature/e2e"
        assert verified.json()["status"] == "dirty"
        assert verified.json()["last_verified_at"]

        removed = client.delete(f"/api/projects/{project_id}/workspaces/{workspace_id}", headers=bearer)
        assert removed.status_code == 204
        assert client.get(f"/api/projects/{project_id}/workspaces", headers=bearer).json() == []

        unbound = client.delete(f"/api/projects/{project_id}/repository", headers=bearer)
        assert unbound.status_code == 204
        assert client.get(f"/api/projects/{project_id}/repository", headers=bearer).status_code == 404


def test_repository_and_workspace_are_tenant_scoped():
    from fastapi.testclient import TestClient
    from services.api.main import app

    with TestClient(app) as client:
        owner = _account("Owner Tenant", "owner@example.test")
        stranger = _account("Stranger Tenant", "stranger@example.test")
        project_id = _project(client, owner)
        _bind_repository(client, owner, project_id)
        device_id = _registered_device(owner)
        workspace = client.post(
            f"/api/projects/{project_id}/workspaces",
            headers=_bearer(owner),
            json={
                "device_id": device_id,
                "local_path": LOCAL_PATH,
                "git_root": GIT_ROOT,
                "branch": "main",
                "status": "active",
            },
        )
        assert workspace.status_code == 201
        workspace_id = workspace.json()["id"]

        stranger_bearer = _bearer(stranger)
        assert client.get(f"/api/projects/{project_id}/repository", headers=stranger_bearer).status_code == 404
        assert client.get(f"/api/projects/{project_id}/workspaces", headers=stranger_bearer).status_code == 404
        assert client.put(
            f"/api/projects/{project_id}/repository",
            headers=stranger_bearer,
            json={"repository_identity": "other", "default_branch": "main"},
        ).status_code == 404
        assert client.post(
            f"/api/projects/{project_id}/workspaces",
            headers=stranger_bearer,
            json={"device_id": "x", "local_path": GIT_ROOT, "git_root": GIT_ROOT},
        ).status_code == 404
        assert client.patch(
            f"/api/projects/{project_id}/workspaces/{workspace_id}",
            headers=stranger_bearer,
            json={"status": "missing"},
        ).status_code == 404


def test_workspace_path_validation():
    from fastapi.testclient import TestClient
    from services.api.main import app

    with TestClient(app) as client:
        account = _account("Path Tenant", "path@example.test")
        bearer = _bearer(account)
        project_id = _project(client, account)
        _bind_repository(client, account, project_id)
        device_id = _registered_device(account)

        def bind(local_path: str, git_root: str = GIT_ROOT):
            return client.post(
                f"/api/projects/{project_id}/workspaces",
                headers=bearer,
                json={"device_id": device_id, "local_path": local_path, "git_root": git_root},
            )

        assert bind("relative/path").status_code == 422
        assert bind("/tmp/../etc").status_code == 422
        assert bind("/Users/audit/OtherRepo", "/Users/audit/IntellectualPlatform").status_code == 422
        assert bind(LOCAL_PATH).status_code == 201


def test_database_rejects_workspace_from_another_project_repository():
    from fastapi.testclient import TestClient
    from services.api.database import connect, is_integrity_error
    from services.api.main import app

    with TestClient(app) as client:
        account = _account("Project Binding Tenant", "project-binding@example.test")
        project_a = _project(client, account, "project-a")
        project_b = _project(client, account, "project-b")
        _bind_repository(client, account, project_a)
        repository_b = _bind_repository(client, account, project_b)
        db = connect(account["user"]["tenant_id"])
        try:
            try:
                db.execute(
                    "INSERT INTO project_workspaces(id,tenant_id,project_id,repository_id,device_id,"
                    "local_path,git_root,status) VALUES(?,?,?,?,?,?,?,'active')",
                    (
                        str(uuid.uuid4()), account["user"]["tenant_id"], project_a,
                        repository_b["id"], "wrong-project-device", LOCAL_PATH, GIT_ROOT,
                    ),
                )
            except Exception as error:
                assert is_integrity_error(error)
                db.rollback()
            else:
                raise AssertionError("workspace must reference a repository from the same project")
        finally:
            db.close()


def test_run_index_records_project_repository_and_workspace():
    from fastapi.testclient import TestClient
    from services.api.database import connect
    from services.api.execution_events import ensure_execution_run
    from services.api.main import app
    from services.api.project_context import resolve_project_run_context

    with TestClient(app) as client:
        account = _account("Run Tenant", "run@example.test")
        bearer = _bearer(account)
        project_id = _project(client, account)
        repository = _bind_repository(client, account, project_id)
        device_id = _registered_device(account)
        workspace = client.post(
            f"/api/projects/{project_id}/workspaces",
            headers=bearer,
            json={
                "device_id": device_id,
                "local_path": LOCAL_PATH,
                "git_root": GIT_ROOT,
                "branch": "main",
                "status": "active",
            },
        ).json()

        tenant_id = account["user"]["tenant_id"]
        db = connect(tenant_id)
        try:
            repository_id, workspace_id = resolve_project_run_context(db, tenant_id, project_id)
            assert repository_id == repository["id"]
            assert workspace_id is None
            _, workspace_id = resolve_project_run_context(
                db, tenant_id, project_id, device_id=device_id,
            )
            assert workspace_id == workspace["id"]

            run_id = str(uuid.uuid4())
            ensure_execution_run(
                db, tenant_id, run_id, project_id=project_id,
                repository_id=repository_id, workspace_id=workspace_id,
            )
            row = db.execute(
                "SELECT project_id,repository_id,workspace_id FROM execution_runs "
                "WHERE tenant_id=? AND id=?",
                (tenant_id, run_id),
            ).fetchone()
            assert str(row["project_id"]) == project_id
            assert str(row["repository_id"]) == repository["id"]
            assert str(row["workspace_id"]) == workspace["id"]
        finally:
            db.close()


def test_explicit_workspace_requires_project_repository():
    from fastapi import HTTPException
    from fastapi.testclient import TestClient
    from services.api.database import connect
    from services.api.main import app
    from services.api.project_context import resolve_project_run_context

    with TestClient(app) as client:
        account = _account("No Repo Tenant", "no-repo@example.test")
        project_id = _project(client, account)
        tenant_id = account["user"]["tenant_id"]
        db = connect(tenant_id)
        try:
            try:
                resolve_project_run_context(db, tenant_id, project_id, workspace_id="unrelated")
            except HTTPException as error:
                assert error.status_code == 409
            else:
                raise AssertionError("an explicit workspace must not be silently ignored")
        finally:
            db.close()


def test_worktree_binding_is_task_scoped_and_hides_device_paths():
    from fastapi.testclient import TestClient
    from services.api.main import app

    with TestClient(app) as client:
        account = _account("Worktree Tenant", "worktree@example.test")
        bearer = _bearer(account)
        project_id = _project(client, account, "worktree-project")
        _bind_repository(client, account, project_id)
        device_id = _registered_device(account)
        workspace = client.post(
            f"/api/projects/{project_id}/workspaces", headers=bearer,
            json={"device_id": device_id, "local_path": LOCAL_PATH,
                  "git_root": GIT_ROOT, "branch": "main", "status": "active"},
        )
        assert workspace.status_code == 201, workspace.text
        task = client.post(
            "/api/tasks", headers=bearer,
            json={
                "project_id": project_id, "title": "Implement scoped change",
                "files_scope": {
                    "allowed_paths": ["services/api/**"], "denied_paths": ["services/api/secrets/**"],
                    "read_permissions": True, "write_permissions": True,
                    "delete_permissions": False,
                },
            },
        )
        assert task.status_code == 201, task.text
        body = {
            "workspace_id": workspace.json()["id"], "task_id": task.json()["id"],
            "device_id": device_id, "path": "/Users/audit/IntellectualPlatform-worktrees/task-1",
            "branch": "feature/scoped-task", "base_commit": "a" * 40,
        }
        bound = client.post(f"/api/projects/{project_id}/worktrees", headers=bearer, json=body)
        assert bound.status_code == 201, bound.text
        assert "path" not in bound.json()
        listed = client.get(f"/api/projects/{project_id}/worktrees", headers=bearer)
        assert listed.status_code == 200
        assert listed.json()[0]["id"] == bound.json()["id"]
        assert "path" not in listed.json()[0]

        from services.api.database import connect
        run_id = str(uuid.uuid4())
        db = connect(account["user"]["tenant_id"])
        try:
            db.execute(
                "INSERT INTO agent_runs(id,tenant_id,user_id,question,status,task_id,device_id,worktree_id) "
                "VALUES(?,?,?,'cancel lifecycle test','running',?,?,?)",
                (run_id, account["user"]["tenant_id"], account["user"]["id"],
                 task.json()["id"], device_id, bound.json()["id"]),
            )
            db.execute(
                "UPDATE agent_worktrees SET status='reserved',assigned_run_id=? "
                "WHERE tenant_id=? AND id=?",
                (run_id, account["user"]["tenant_id"], bound.json()["id"]),
            )
            db.execute(
                "UPDATE agent_runs SET status='cancelled' WHERE tenant_id=? AND id=?",
                (account["user"]["tenant_id"], run_id),
            )
            db.execute(
                "INSERT INTO file_scope_audit(tenant_id,agent_run_id,task_id,worktree_id,device_id,"
                "operation,normalized_path,decision,rejection_reason) VALUES(?,?,?,?,?,'local_write_file',"
                "'services/api/routers/example.py','deny','test denial')",
                (account["user"]["tenant_id"], run_id, task.json()["id"],
                 bound.json()["id"], device_id),
            )
            status = db.execute(
                "SELECT status FROM agent_worktrees WHERE tenant_id=? AND id=?",
                (account["user"]["tenant_id"], bound.json()["id"]),
            ).fetchone()["status"]
            db.commit()
        finally:
            db.close()
        assert status == "cleanup_pending"
        audit = client.get(f"/api/agent/runs/{run_id}/files-scope-audit", headers=bearer)
        assert audit.status_code == 200, audit.text
        assert audit.json()[0]["decision"] == "deny"
        assert audit.json()[0]["normalized_path"] == "services/api/routers/example.py"

        other_project = _project(client, account, "worktree-other")
        rejected = client.post(f"/api/projects/{other_project}/worktrees", headers=bearer, json=body)
        assert rejected.status_code == 422
