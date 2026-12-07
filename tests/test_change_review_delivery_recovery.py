"""E2E-05e：交付审计与失败恢复的服务端测试。

用 mock 设备验证：
* 审计时间线与一致性校验能发现断链；
* 回滚未提交的 Apply（modified 还原 + added 删除），预检失败不写入；
* 已提交的 Apply 拒绝回滚；
* CI 重跑产生新记录并能从失败恢复为 verified；
* 清理报告目录/分支分别的结果，运行中的 Worktree 拒绝清理。
"""
from __future__ import annotations

import json
from unittest.mock import patch
from uuid import uuid4

from fastapi.testclient import TestClient

from fixtures.change_review import new_tenant, tenant_db
from services.api.main import app
from services.change_review.delivery import apply as delivery_apply
from test_change_review_delivery_apply import DIFF, _clean_scenario, _grant, _target

HEADERS = lambda account: {"Authorization": f"Bearer {account['access_token']}"}

ADDED_DIFF = (
    "diff --git a/src/new.py b/src/new.py\n"
    "new file mode 100644\n"
    "index 0000000..1234567\n"
    "--- /dev/null\n"
    "+++ b/src/new.py\n"
    "@@ -0,0 +1,2 @@\n"
    "+added line one\n"
    "+added line two\n"
)


class FakeDevice:
    """模拟设备文件系统 + 受控 git / 清理工具。"""

    def __init__(self, base_head: str):
        self.base_head = base_head
        self.files: dict[str, str] = {
            "src/auth.py": "def auth(user):\n    old()\n    return 1\n"
        }
        self.backups: dict[str, str] = {}
        self.commits: list[str] = []
        self.cleanups: list[dict] = []
        self.cleanup_result = {"removed": True, "branchRemoved": True, "branchError": ""}

    def _token(self, path: str) -> str:
        return f"tok-{len(self.backups)}-{path.split('/')[-1]}"

    def __call__(self, tenant_id, device_id, execution_context, tool, arguments):
        if tool == "local_read_file":
            path = arguments["path"]
            if path not in self.files:
                raise RuntimeError(f"'{path}' does not exist")
            return {"content": self.files[path]}
        if tool == "local_apply_patch":
            path = arguments["path"]
            content = self.files[path]
            token = self._token(path)
            self.backups[token] = content
            for edit in arguments["edits"]:
                assert content.count(edit["old"]) == 1
                content = content.replace(edit["old"], edit["new"], 1)
            self.files[path] = content
            return {"backup": token}
        if tool == "local_write_file":
            path = arguments["path"]
            self.files[path] = arguments["content"]
            return {"backup": None}
        if tool == "local_delete_file":
            path = arguments["path"]
            token = self._token(path)
            self.backups[token] = self.files[path]
            del self.files[path]
            return {"backup": token, "deleted": True}
        if tool == "local_restore_backup":
            path = arguments["path"]
            backup = arguments["backup"]
            self.files[path] = self.backups[backup]
            return {"path": path, "reverted": True}
        if tool == "local_git_commit":
            expected = self.commits[-1] if self.commits else self.base_head
            assert arguments["expected_head"] == expected
            commit = (uuid4().hex + uuid4().hex)[:40]
            self.commits.append(commit)
            return {
                "commit": commit,
                "parent": arguments["expected_head"],
                "branch": "ipx/test",
                "files": len(arguments["paths"]),
                "message": arguments["message"],
            }
        if tool == "local_git_merge":
            return {
                "head": (uuid4().hex + uuid4().hex)[:40],
                "targetBranch": arguments["target_branch"],
                "branch": "ipx/test",
                "mergedCommit": arguments["expected_head"],
            }
        if tool == "local_git_cleanup":
            self.cleanups.append(arguments)
            return dict(self.cleanup_result)
        raise AssertionError(f"unexpected tool {tool}")


def _prepare(*, files=None, allow_delete: bool = True) -> tuple[dict, dict, str, FakeDevice, TestClient]:
    account = new_tenant("Recovery Setup")
    tenant_id = account["user"]["tenant_id"]
    db = tenant_db(tenant_id)
    try:
        data = _clean_scenario(db, tenant_id)
        if files:
            digest_id = data["digest_id"]
            db.execute(
                "UPDATE change_digests SET digest=? WHERE tenant_id=? AND id=?",
                (json.dumps({"files": files}), tenant_id, digest_id),
            )
            db.commit()
        worktree_id = _target(db, tenant_id, account)
        if allow_delete:
            task_id = db.execute(
                "SELECT task_id FROM agent_worktrees WHERE tenant_id=? AND id=?",
                (tenant_id, worktree_id),
            ).fetchone()["task_id"]
            db.execute(
                "UPDATE tasks SET files_scope=?::jsonb WHERE tenant_id=? AND id=?",
                (
                    json.dumps(
                        {
                            "version": 1,
                            "allowed_paths": ["src/**", "tests/**"],
                            "denied_paths": [],
                            "read_permissions": True,
                            "write_permissions": True,
                            "delete_permissions": True,
                        }
                    ),
                    tenant_id,
                    str(task_id),
                ),
            )
            db.commit()
        data["worktree_id"] = worktree_id
        data["authorization_id"] = _grant(db, tenant_id, data["session_id"], account)
    finally:
        db.close()
    return account, data, worktree_id, FakeDevice("0" * 40), TestClient(app)


def _apply(client, account, data, device, worktree_id):
    with patch.object(delivery_apply, "_device_call", device):
        plan = client.post(
            f"/api/change-reviews/sessions/{data['session_id']}/delivery-apply/plan",
            headers=HEADERS(account),
            json={"worktreeId": worktree_id},
        )
        assert plan.status_code == 200, plan.text
        body = plan.json()
        assert body["ready"] is True, body
        applied = client.post(
            f"/api/change-reviews/sessions/{data['session_id']}/delivery-apply",
            headers=HEADERS(account),
            json={
                "authorizationId": data["authorization_id"],
                "worktreeId": worktree_id,
                "planHash": body["planHash"],
            },
        )
        assert applied.status_code == 200, applied.text
        return applied.json()["apply"]["id"]


def _commit(client, account, data, apply_id):
    response = client.post(
        f"/api/change-reviews/sessions/{data['session_id']}/delivery-commit",
        headers=HEADERS(account),
        json={"applyId": apply_id, "message": "e2e-05e: commit"},
    )
    assert response.status_code == 200, response.text
    return response.json()["commit"]["id"]


def test_audit_reports_chain_consistency():
    account, data, worktree_id, device, client = _prepare()
    with client, patch.object(delivery_apply, "_device_call", device):
        apply_id = _apply(client, account, data, device, worktree_id)
        commit_id = _commit(client, account, data, apply_id)
        ci = client.post(
            f"/api/change-reviews/sessions/{data['session_id']}/delivery-ci",
            headers=HEADERS(account),
            json={"commitId": commit_id},
        )
        assert ci.status_code == 200, ci.text

        audit = client.get(
            f"/api/change-reviews/sessions/{data['session_id']}/delivery-audit",
            headers=HEADERS(account),
        )
        assert audit.status_code == 200, audit.text
        view = audit.json()
        assert view["consistent"] is True, view["consistency"]
        stages = [step["stage"] for step in view["steps"]]
        for stage in ("authorization", "apply", "commit", "ci"):
            assert stage in stages, stages
        assert view["counts"]["applies"] == 1
        assert view["counts"]["commits"] == 1
        assert any(
            action["action"] == "CLEANUP_WORKTREE" for action in view["recoverable"]
        )


def test_audit_detects_broken_chain_after_tamper():
    account, data, worktree_id, device, client = _prepare()
    with client, patch.object(delivery_apply, "_device_call", device):
        apply_id = _apply(client, account, data, device, worktree_id)
        commit_id = _commit(client, account, data, apply_id)
        client.post(
            f"/api/change-reviews/sessions/{data['session_id']}/delivery-ci",
            headers=HEADERS(account),
            json={"commitId": commit_id},
        )
        device.files["src/auth.py"] = "tampered\n"
        failed = client.post(
            f"/api/change-reviews/sessions/{data['session_id']}/delivery-ci",
            headers=HEADERS(account),
            json={"commitId": commit_id},
        )
        assert failed.status_code == 409, failed.text

        audit = client.get(
            f"/api/change-reviews/sessions/{data['session_id']}/delivery-audit",
            headers=HEADERS(account),
        )
        view = audit.json()
        assert view["consistent"] is False
        bad = [item for item in view["consistency"] if not item["ok"]]
        assert any(item["code"] == "CI_RESULT" for item in bad), bad
        assert any(
            action["action"] == "RETRY_CI" for action in view["recoverable"]
        )


def test_rollback_apply_restores_modified_and_deletes_added():
    files = [
        {"path": "src/auth.py", "status": "modified", "diff": DIFF},
        {"path": "src/new.py", "status": "added", "diff": ADDED_DIFF},
    ]
    account, data, worktree_id, device, client = _prepare(files=files)
    with client, patch.object(delivery_apply, "_device_call", device):
        apply_id = _apply(client, account, data, device, worktree_id)
        assert "src/new.py" in device.files
        assert "verify(user)" in device.files["src/auth.py"]

        rolled = client.post(
            f"/api/change-reviews/sessions/{data['session_id']}/delivery-recover",
            headers=HEADERS(account),
            json={"action": "ROLLBACK_APPLY", "applyId": apply_id},
        )
        assert rolled.status_code == 200, rolled.text
        payload = rolled.json()
        assert payload["recovery"]["status"] == "recovered"
        statuses = {item["path"]: item["status"] for item in payload["recovery"]["files"]}
        assert statuses["src/auth.py"] == "reverted"
        assert statuses["src/new.py"] == "deleted"
        assert "new.py" not in device.files
        assert "old()" in device.files["src/auth.py"]

        replay = client.post(
            f"/api/change-reviews/sessions/{data['session_id']}/delivery-recover",
            headers=HEADERS(account),
            json={"action": "ROLLBACK_APPLY", "applyId": apply_id},
        )
        assert replay.status_code == 200
        assert replay.json()["reused"] is True


def test_rollback_rejects_committed_apply():
    account, data, worktree_id, device, client = _prepare()
    with client, patch.object(delivery_apply, "_device_call", device):
        apply_id = _apply(client, account, data, device, worktree_id)
        _commit(client, account, data, apply_id)
        rolled = client.post(
            f"/api/change-reviews/sessions/{data['session_id']}/delivery-recover",
            headers=HEADERS(account),
            json={"action": "ROLLBACK_APPLY", "applyId": apply_id},
        )
        assert rolled.status_code == 409
        assert "已提交" in rolled.json()["detail"]["message"]


def test_rollback_preflight_blocks_when_content_changed():
    account, data, worktree_id, device, client = _prepare()
    with client, patch.object(delivery_apply, "_device_call", device):
        apply_id = _apply(client, account, data, device, worktree_id)
        device.files["src/auth.py"] = "manual edit after apply\n"
        rolled = client.post(
            f"/api/change-reviews/sessions/{data['session_id']}/delivery-recover",
            headers=HEADERS(account),
            json={"action": "ROLLBACK_APPLY", "applyId": apply_id},
        )
        assert rolled.status_code == 409, rolled.text
        detail = rolled.json()["detail"]
        assert "预检未通过" in detail["message"]
        assert detail["latest"]["conflicts"][0]["code"] == "CONTENT_CHANGED"
        # 预检失败不写入任何文件
        assert device.files["src/auth.py"] == "manual edit after apply\n"


def test_retry_ci_creates_new_run_and_recovers_after_fix():
    account, data, worktree_id, device, client = _prepare()
    with client, patch.object(delivery_apply, "_device_call", device):
        apply_id = _apply(client, account, data, device, worktree_id)
        commit_id = _commit(client, account, data, apply_id)
        # 让第一次校验失败
        device.files["src/auth.py"] = "tampered\n"
        first = client.post(
            f"/api/change-reviews/sessions/{data['session_id']}/delivery-ci",
            headers=HEADERS(account),
            json={"commitId": commit_id},
        )
        assert first.status_code == 409
        first_id = first.json()["detail"]["latest"]["id"]

        # 修复内容后重跑：必须产生新记录并变成 verified
        device.files["src/auth.py"] = (
            "def auth(user):\n    verify(user)\n    return 1\n"
        )
        retried = client.post(
            f"/api/change-reviews/sessions/{data['session_id']}/delivery-recover",
            headers=HEADERS(account),
            json={"action": "RETRY_CI", "commitId": commit_id},
        )
        assert retried.status_code == 200, retried.text
        second = retried.json()["ci"]
        assert second["id"] != first_id
        assert second["result"] == "verified"


def test_cleanup_partial_when_branch_not_merged():
    account, data, worktree_id, device, client = _prepare()
    device.cleanup_result = {
        "removed": True,
        "branchRemoved": False,
        "branchError": "git branch failed: not fully merged",
    }
    with client, patch.object(delivery_apply, "_device_call", device):
        _apply(client, account, data, device, worktree_id)
        response = client.post(
            f"/api/change-reviews/sessions/{data['session_id']}/delivery-cleanup",
            headers=HEADERS(account),
            json={"worktreeId": worktree_id},
        )
        assert response.status_code == 200, response.text
        cleanup = response.json()["cleanup"]
        assert cleanup["status"] == "partial"
        assert cleanup["pathRemoved"] is True
        assert cleanup["branchRemoved"] is False
        assert "not fully merged" in cleanup["branchError"]
        replay = client.post(
            f"/api/change-reviews/sessions/{data['session_id']}/delivery-cleanup",
            headers=HEADERS(account),
            json={"worktreeId": worktree_id},
        )
        assert replay.json()["reused"] is True


def test_cleanup_rejects_running_worktree():
    account, data, worktree_id, device, client = _prepare()
    with client, patch.object(delivery_apply, "_device_call", device):
        _apply(client, account, data, device, worktree_id)
    db = tenant_db(account["user"]["tenant_id"])
    try:
        db.execute(
            "UPDATE agent_worktrees SET status='running' WHERE tenant_id=? AND id=?",
            (account["user"]["tenant_id"], worktree_id),
        )
        db.commit()
    finally:
        db.close()
    with client, patch.object(delivery_apply, "_device_call", device):
        response = client.post(
            f"/api/change-reviews/sessions/{data['session_id']}/delivery-cleanup",
            headers=HEADERS(account),
            json={"worktreeId": worktree_id},
        )
        assert response.status_code == 409
        assert "运行" in response.json()["detail"]


def test_cleanup_rejects_worktree_outside_session():
    account, data, worktree_id, device, client = _prepare()
    with client, patch.object(delivery_apply, "_device_call", device):
        response = client.post(
            f"/api/change-reviews/sessions/{data['session_id']}/delivery-cleanup",
            headers=HEADERS(account),
            json={"worktreeId": worktree_id},
        )
        assert response.status_code == 409
        assert "不属于当前会话" in response.json()["detail"]
