"""E2E-05d：受控 Commit / 本地 CI 门禁 / Merge 的服务端测试。

不调用真实设备，用 monkeypatch 模拟 device git 工具，验证：
* Commit 只接受 applied 的 Apply，且授权链必须仍有效；
* CI 逐文件比对内容哈希，失败会阻断 Merge；
* Merge 必须显式指定目标分支，且要求 CI verified；
* 全链路幂等重放（commit / ci / merge 各自 request_hash 复用）。
"""
from __future__ import annotations

import hashlib
import json
from unittest.mock import patch
from uuid import uuid4

from fastapi.testclient import TestClient

from test_change_review_delivery_apply import DIFF, _clean_scenario, _grant, _target
from fixtures.change_review import new_tenant, tenant_db
from services.api.main import app
from services.change_review.delivery import apply as delivery_apply
from services.change_review.delivery import commit as delivery_commit

HEADERS = lambda account: {"Authorization": f"Bearer {account['access_token']}"}


class FakeDevice:
    """模拟设备：文件内容随 apply 更新；git 工具返回确定的 commit 链。"""

    def __init__(self, base_head: str):
        self.base_head = base_head
        self.content = {"src/auth.py": "def auth(user):\n    old()\n    return 1\n"}
        self.commits: list[str] = []
        self.merges: list[dict] = []

    def __call__(self, tenant_id, device_id, execution_context, tool, arguments):
        if tool == "local_read_file":
            return {"content": self.content[arguments["path"]]}
        if tool == "local_apply_patch":
            path = arguments["path"]
            content = self.content[path]
            for edit in arguments["edits"]:
                assert content.count(edit["old"]) == 1
                content = content.replace(edit["old"], edit["new"], 1)
            self.content[path] = content
            return {"backup": "bak"}
        if tool == "local_git_commit":
            assert arguments["expected_head"] == (self.commits[-1] if self.commits else self.base_head)
            commit = (uuid4().hex + uuid4().hex)[:40]  # 40-hex，模拟 git commit id
            self.commits.append(commit)
            return {
                "commit": commit,
                "parent": arguments["expected_head"],
                "branch": "ipx/test",
                "files": len(arguments["paths"]),
                "message": arguments["message"],
            }
        if tool == "local_git_merge":
            assert arguments["expected_head"] == self.commits[-1]
            self.merges.append(arguments)
            return {
                "head": (uuid4().hex + uuid4().hex)[:40],
                "targetBranch": arguments["target_branch"],
                "branch": "ipx/test",
                "mergedCommit": arguments["expected_head"],
            }
        raise AssertionError(f"unexpected tool {tool}")


def _apply_once(client, account, data, worktree_id, device: FakeDevice):
    """走一遍真实 plan → apply（mock 设备），返回 apply id。"""
    with patch.object(delivery_apply, "_device_call", device):
        plan = client.post(
            f"/api/change-reviews/sessions/{data['session_id']}/delivery-apply/plan",
            headers=HEADERS(account),
            json={"worktreeId": worktree_id},
        )
        assert plan.status_code == 200, plan.text
        plan_body = plan.json()
        assert plan_body["ready"] is True, plan_body
        applied = client.post(
            f"/api/change-reviews/sessions/{data['session_id']}/delivery-apply",
            headers=HEADERS(account),
            json={
                "authorizationId": data["authorization_id"],
                "worktreeId": worktree_id,
                "planHash": plan_body["planHash"],
            },
        )
        assert applied.status_code == 200, applied.text
        return applied.json()["apply"]["id"]


def _prepare() -> tuple[dict, dict, str, FakeDevice, TestClient]:
    """建会话 + 授权 + mock 设备，返回 (account, data, worktree_id, device, client)。"""
    account = new_tenant("Commit Setup")
    tenant_id = account["user"]["tenant_id"]
    db = tenant_db(tenant_id)
    try:
        data = _clean_scenario(db, tenant_id)
        worktree_id = _target(db, tenant_id, account)
        auth_id = _grant(db, tenant_id, data["session_id"], account)
        data["authorization_id"] = auth_id
    finally:
        db.close()
    device = FakeDevice("0" * 40)
    return account, data, worktree_id, device, TestClient(app)


def test_commit_ci_merge_happy_path_and_idempotent_replay():
    account, data, worktree_id, device, client = _prepare()
    with client, patch.object(delivery_apply, "_device_call", device):
        apply_id = _apply_once(client, account, data, worktree_id, device)

        committed = client.post(
            f"/api/change-reviews/sessions/{data['session_id']}/delivery-commit",
            headers=HEADERS(account),
            json={"applyId": apply_id, "message": "e2e-05d: commit applied changes"},
        )
        assert committed.status_code == 200, committed.text
        commit = committed.json()["commit"]
        assert commit["status"] == "committed"
        assert commit["applyId"] == apply_id
        assert len(commit["commitHash"]) == 40
        assert commit["fileCount"] == 1

        replay = client.post(
            f"/api/change-reviews/sessions/{data['session_id']}/delivery-commit",
            headers=HEADERS(account),
            json={"applyId": apply_id, "message": "e2e-05d: commit applied changes"},
        )
        assert replay.status_code == 200
        assert replay.json()["reused"] is True
        assert replay.json()["commit"]["id"] == commit["id"]

        ci = client.post(
            f"/api/change-reviews/sessions/{data['session_id']}/delivery-ci",
            headers=HEADERS(account),
            json={"commitId": commit["id"]},
        )
        assert ci.status_code == 200, ci.text
        ci_body = ci.json()
        assert ci_body["ci"]["result"] == "verified"
        assert ci_body["ci"]["checks"][0]["ok"] is True

        merged = client.post(
            f"/api/change-reviews/sessions/{data['session_id']}/delivery-merge",
            headers=HEADERS(account),
            json={
                "commitId": commit["id"],
                "targetBranch": "codex/e2e-04b-desktop-orchestration",
                "message": "e2e-05d: merge delivery",
            },
        )
        assert merged.status_code == 200, merged.text
        merge = merged.json()
        assert merge["merge"]["status"] == "merged"
        assert merge["merge"]["targetBranch"] == "codex/e2e-04b-desktop-orchestration"
        assert len(merge["merge"]["headAfter"]) == 40

        merge_replay = client.post(
            f"/api/change-reviews/sessions/{data['session_id']}/delivery-merge",
            headers=HEADERS(account),
            json={
                "commitId": commit["id"],
                "targetBranch": "codex/e2e-04b-desktop-orchestration",
                "message": "e2e-05d: merge delivery",
            },
        )
        assert merge_replay.status_code == 200
        assert merge_replay.json()["reused"] is True

        history = client.get(
            f"/api/change-reviews/sessions/{data['session_id']}/delivery-commits",
            headers=HEADERS(account),
        )
        assert history.status_code == 200
        items = history.json()["items"]
        assert items[0]["id"] == commit["id"]
        assert items[0]["ci"]["result"] == "verified"
        assert items[0]["merges"][0]["status"] == "merged"


def test_commit_rejects_unknown_apply():
    account, data, worktree_id, device, client = _prepare()
    with client:
        response = client.post(
            f"/api/change-reviews/sessions/{data['session_id']}/delivery-commit",
            headers=HEADERS(account),
            json={"applyId": str(uuid4()), "message": "nope"},
        )
        assert response.status_code == 409, response.text


def test_merge_requires_verified_ci():
    account, data, worktree_id, device, client = _prepare()
    with client, patch.object(delivery_apply, "_device_call", device):
        apply_id = _apply_once(client, account, data, worktree_id, device)
        committed = client.post(
            f"/api/change-reviews/sessions/{data['session_id']}/delivery-commit",
            headers=HEADERS(account),
            json={"applyId": apply_id, "message": "commit before ci"},
        )
        assert committed.status_code == 200, committed.text
        commit_id = committed.json()["commit"]["id"]

        merged = client.post(
            f"/api/change-reviews/sessions/{data['session_id']}/delivery-merge",
            headers=HEADERS(account),
            json={"commitId": commit_id, "targetBranch": "main", "message": "no ci"},
        )
        assert merged.status_code == 409
        assert "交付校验" in merged.json()["detail"]["message"]


def test_ci_failure_blocks_merge():
    account, data, worktree_id, device, client = _prepare()
    with client, patch.object(delivery_apply, "_device_call", device):
        apply_id = _apply_once(client, account, data, worktree_id, device)
        committed = client.post(
            f"/api/change-reviews/sessions/{data['session_id']}/delivery-commit",
            headers=HEADERS(account),
            json={"applyId": apply_id, "message": "commit for tamper test"},
        )
        commit_id = committed.json()["commit"]["id"]

        # 篡改设备内容：CI 必须失败
        device.content["src/auth.py"] = "tampered\n"
        ci = client.post(
            f"/api/change-reviews/sessions/{data['session_id']}/delivery-ci",
            headers=HEADERS(account),
            json={"commitId": commit_id},
        )
        assert ci.status_code == 409, ci.text
        detail = ci.json()["detail"]
        assert detail["latest"]["result"] == "failed"
        assert detail["latest"]["checks"][0]["ok"] is False

        merged = client.post(
            f"/api/change-reviews/sessions/{data['session_id']}/delivery-merge",
            headers=HEADERS(account),
            json={"commitId": commit_id, "targetBranch": "main", "message": "should fail"},
        )
        assert merged.status_code == 409
        assert "交付校验未通过" in merged.json()["detail"]["message"]


def test_merge_rejects_invalid_target_branch():
    account, data, worktree_id, device, client = _prepare()
    with client, patch.object(delivery_apply, "_device_call", device):
        apply_id = _apply_once(client, account, data, worktree_id, device)
        committed = client.post(
            f"/api/change-reviews/sessions/{data['session_id']}/delivery-commit",
            headers=HEADERS(account),
            json={"applyId": apply_id, "message": "commit for branch test"},
        )
        commit_id = committed.json()["commit"]["id"]
        client.post(
            f"/api/change-reviews/sessions/{data['session_id']}/delivery-ci",
            headers=HEADERS(account),
            json={"commitId": commit_id},
        )
        for bad in ("../evil", "HEAD", "-flag", ""):
            merged = client.post(
                f"/api/change-reviews/sessions/{data['session_id']}/delivery-merge",
                headers=HEADERS(account),
                json={"commitId": commit_id, "targetBranch": bad, "message": "bad branch"},
            )
            assert merged.status_code in (409, 422), (bad, merged.text)
