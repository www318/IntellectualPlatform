"""变更审阅：模型分组归一化与接口错误语义。

分组结果只允许引用输入中真实存在的文件；统计按输入重算；模型不可用或
输出不可解析时必须显式失败，而不是返回一份看起来像 AI 结果的降级数据。
"""
from __future__ import annotations

import pytest
from fastapi import HTTPException

from conftest import register_account
from services.model_gateway.client import ChatResult

FILES = [
    {"path": "packages/cli/src/index.ts", "status": "modified", "additions": 6, "deletions": 2},
    {"path": "packages/daemon/src/settings.ts", "status": "modified", "additions": 18, "deletions": 1},
    {"path": "README.md", "status": "added", "additions": 4, "deletions": 0},
]


def _models(files=FILES):
    from services.api.routers.code_review import ReviewFile

    return [ReviewFile(**item) for item in files]


def test_large_changesets_are_accepted():
    from services.api.routers.code_review import CodeReviewRequest

    files = [
        {"path": f"src/f{index}.ts", "status": "modified", "additions": 1, "deletions": 0}
        for index in range(337)
    ]
    body = CodeReviewRequest(branch="main", files=files)
    assert len(body.files) == 337


def test_unknown_paths_are_dropped_and_stats_are_recomputed():
    from services.api.routers.code_review import normalize_review_payload

    groups, ungrouped = normalize_review_payload(
        {
            "groups": [
                {
                    "title": "命令行参数",
                    "summary": "新增 --analyze 开关。",
                    "files": ["packages/cli/src/index.ts", "invented/path.ts"],
                    "additions": 99999,
                    "deletions": 99999,
                }
            ]
        },
        _models(),
    )
    assert [group["files"] for group in groups] == [["packages/cli/src/index.ts"]]
    assert groups[0]["additions"] == 6
    assert groups[0]["deletions"] == 2
    assert ungrouped == ["packages/daemon/src/settings.ts", "README.md"]


def test_a_file_is_assigned_to_at_most_one_group():
    from services.api.routers.code_review import normalize_review_payload

    groups, ungrouped = normalize_review_payload(
        {
            "groups": [
                {"title": "甲", "summary": "", "files": ["README.md"]},
                {"title": "乙", "summary": "", "files": ["README.md", "packages/daemon/src/settings.ts"]},
            ]
        },
        _models(),
    )
    assert [group["title"] for group in groups] == ["甲", "乙"]
    assert groups[1]["files"] == ["packages/daemon/src/settings.ts"]
    assert "README.md" not in ungrouped


def test_empty_groups_are_filtered():
    from services.api.routers.code_review import normalize_review_payload

    groups, _ = normalize_review_payload(
        {"groups": [{"title": "空组", "summary": "", "files": []}, {"title": "文档", "summary": "", "files": ["README.md"]}]},
        _models(),
    )
    assert [group["title"] for group in groups] == ["文档"]
    assert groups[0]["id"] == "g1"


def test_group_count_is_capped():
    from services.api.routers.code_review import normalize_review_payload

    files = [
        {"path": f"src/f{index}.ts", "status": "modified", "additions": 1, "deletions": 0}
        for index in range(10)
    ]
    payload = {"groups": [{"title": f"组{index}", "summary": "", "files": [f"src/f{index}.ts"]} for index in range(10)]}
    groups, ungrouped = normalize_review_payload(payload, _models(files), max_groups=3)
    assert len(groups) == 3
    assert ungrouped == [f"src/f{index}.ts" for index in range(3, 10)]


def test_no_usable_group_is_an_error():
    from services.api.routers.code_review import normalize_review_payload

    with pytest.raises(HTTPException) as error:
        normalize_review_payload({"groups": [{"title": "x", "files": ["unknown.ts"]}]}, _models())
    assert error.value.status_code == 502


class _FakeClient:
    model = "fake-review-model"

    def __init__(self, text: str):
        self.text = text
        self.calls = 0

    def complete(self, messages, *, temperature=None, max_tokens=None):
        self.calls += 1
        assert messages[0]["role"] == "system"
        return ChatResult(text=self.text, model=self.model, prompt_tokens=10, completion_tokens=5, latency_ms=3)


def _account() -> dict:
    return register_account(
        tenant_name="Code Review Tenant",
        name="Code Review User",
        email="code-review@example.test",
    )


def _post(client, headers, **overrides):
    body = {
        "branch": "feat/review",
        "base": "HEAD",
        "files": [
            {
                "path": "packages/cli/src/index.ts",
                "status": "modified",
                "additions": 6,
                "deletions": 2,
                "diff": "@@ -1 +1 @@\n-old\n+new",
            }
        ],
    }
    body.update(overrides)
    return client.post("/api/code-reviews", headers=headers, json=body)


def test_review_endpoint_returns_normalized_groups(monkeypatch):
    from fastapi.testclient import TestClient
    from services.api import routers
    from services.api.main import app

    fake = _FakeClient('{"groups":[{"title":"命令行参数","summary":"新增 analyze 开关。","files":["packages/cli/src/index.ts","ghost.ts"]}]}')
    monkeypatch.setattr(routers.code_review, "get_chat_client", lambda: fake)

    with TestClient(app) as client:
        account = _account()
        response = _post(client, {"Authorization": f"Bearer {account['access_token']}"})
        assert response.status_code == 200, response.text
        payload = response.json()
        assert payload["model"] == "fake-review-model"
        assert payload["totals"] == {"files": 1, "additions": 6, "deletions": 2}
        assert payload["groups"][0]["files"] == ["packages/cli/src/index.ts"]
        assert payload["ungrouped"] == []
    assert fake.calls == 1


def test_review_endpoint_reports_missing_model(monkeypatch):
    from fastapi.testclient import TestClient
    from services.api import routers
    from services.api.main import app

    monkeypatch.setattr(routers.code_review, "get_chat_client", lambda: None)

    with TestClient(app) as client:
        account = _account()
        response = _post(client, {"Authorization": f"Bearer {account['access_token']}"})
        assert response.status_code == 503
        assert "模型" in response.json()["detail"]


def test_review_endpoint_rejects_unusable_model_output(monkeypatch):
    from fastapi.testclient import TestClient
    from services.api import routers
    from services.api.main import app

    monkeypatch.setattr(routers.code_review, "get_chat_client", lambda: _FakeClient("抱歉，我无法完成分组。"))

    with TestClient(app) as client:
        account = _account()
        response = _post(client, {"Authorization": f"Bearer {account['access_token']}"})
        assert response.status_code == 502
