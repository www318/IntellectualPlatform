"""PLG-11：插件市场上架与审核（真库 + TestClient）。

覆盖：提交 → 审核 → 发布 → 目录可见 → 市场来源安装入队、驳回/撤回不进目录、
跨租户不可见 / public 跨租户可见、非管理员 403、决策与发布幂等
（重复同决策不重复写审核时间线）。
"""
from __future__ import annotations

import uuid

import pytest
from fastapi.testclient import TestClient

from conftest import issue_token, register_account
from services.api import database
from services.api.main import app


@pytest.fixture()
def account():
    return register_account("Plugin Market Tenant")


@pytest.fixture()
def headers(account):
    token = issue_token(account["user"]["id"], account["user"]["tenant_id"])
    return {"Authorization": f"Bearer {token}"}


@pytest.fixture()
def client():
    with TestClient(app) as test_client:
        yield test_client


def _manifest(key: str) -> dict:
    return {
        "key": key,
        "name": "Market Demo",
        "version": "1.0.0",
        "type": "tool",
        "runtime": "process",
        "entrypoint": ["python", "main.py"],
        "capabilities": [{"type": "tool", "id": f"{key}.echo"}],
        "permissions": ["tool:execute"],
        "config_schema": {"type": "object", "additionalProperties": False},
        "network": "none",
    }


def _register_plugin(client: TestClient, headers: dict, key: str = "acme.market"):
    created = client.post(
        "/api/plugins", headers=headers,
        json={"key": key, "name": "Market Demo", "version": "1.0.0",
              "kind": "product", "description": "market demo plugin"},
    )
    assert created.status_code == 201, created.text
    plugin_id = created.json()["id"]
    version = client.post(
        f"/api/plugins/{plugin_id}/versions", headers=headers,
        json={"manifest": _manifest(key)},
    )
    assert version.status_code == 201, version.text
    return plugin_id, version.json()["id"]


def _peer_headers(tenant_id: str) -> dict:
    peer_id = str(uuid.uuid4())
    db = database.connect(tenant_id)
    try:
        db.execute(
            "INSERT INTO users(id,tenant_id,email,display_name,password_hash) "
            "VALUES(?,?,'market-peer@example.test','Peer','h')",
            (peer_id, tenant_id),
        )
        db.commit()
    finally:
        db.close()
    return {"Authorization": f"Bearer {issue_token(peer_id, tenant_id)}"}


def _submit(client, headers, plugin_id, **extra):
    response = client.post(
        "/api/plugin-marketplace/submissions", headers=headers,
        json={"plugin_id": plugin_id, **extra},
    )
    assert response.status_code == 201, response.text
    return response.json()


def _decide(client, headers, submission_id, decision, **extra):
    response = client.post(
        f"/api/plugin-marketplace/submissions/{submission_id}/decision",
        headers=headers, json={"decision": decision, **extra},
    )
    assert response.status_code == 200, response.text
    return response.json()


def _publish(client, headers, submission_id, **params):
    response = client.post(
        f"/api/plugin-marketplace/submissions/{submission_id}/publish",
        headers=headers, params=params or None,
    )
    assert response.status_code == 200, response.text
    return response.json()


# ---------------------------------------------------------------------------
# 主流程
# ---------------------------------------------------------------------------

def test_submit_decide_publish_visible_install(client, account, headers):
    plugin_id, version_id = _register_plugin(client, headers)

    submitted = _submit(
        client, headers, plugin_id,
        version_id=version_id, note="first release",
    )
    assert submitted["status"] == "submitted"
    submission_id = submitted["id"]

    # 未发布前：目录为空。
    assert client.get(
        "/api/plugin-marketplace/listings", headers=headers,
    ).json() == []

    # 重复提交复用未终结的提交（不排队多条）。
    again = _submit(client, headers, plugin_id)
    assert again["id"] == submission_id

    # 审核通过（带决策说明 + 幂等键）。
    decided = _decide(
        client, headers, submission_id, "approved", note="lgtm",
    )
    assert decided["status"] == "approved"
    assert decided["decided_by"]

    # 重复同一决策：幂等（同状态、审核时间线不追加）。
    before = client.get(
        f"/api/plugin-marketplace/submissions/{submission_id}",
        headers=headers,
    ).json()
    assert len(before["reviews"]) == 2          # submit + decision
    repeated = client.post(
        f"/api/plugin-marketplace/submissions/{submission_id}/decision",
        headers=headers, json={"decision": "approved"},
    )
    assert repeated.status_code == 200
    assert repeated.json()["status"] == "approved"
    after = client.get(
        f"/api/plugin-marketplace/submissions/{submission_id}",
        headers=headers,
    ).json()
    assert len(after["reviews"]) == 2

    # 发布 → 目录可见。
    published = _publish(client, headers, submission_id)
    assert published["status"] == "published"
    listings = client.get(
        "/api/plugin-marketplace/listings", headers=headers,
    ).json()
    assert len(listings) == 1
    listing = listings[0]
    assert listing["published"] is True
    assert listing["title"] == "Market Demo"
    assert listing["latest_version_id"] == version_id

    # 重复发布：幂等。
    republish = client.post(
        f"/api/plugin-marketplace/submissions/{submission_id}/publish",
        headers=headers,
    )
    assert republish.status_code == 200
    assert republish.json()["status"] == "published"
    assert len(client.get(
        "/api/plugin-marketplace/listings", headers=headers,
    ).json()) == 1

    # 目录详情可读。
    detail = client.get(
        f"/api/plugin-marketplace/listings/{listing['id']}", headers=headers,
    )
    assert detail.status_code == 200
    assert detail.json()["plugin_id"] == plugin_id

    # 市场来源安装：202；非法 source 400；不存在的版本 404。
    installed = client.post(
        f"/api/plugins/{plugin_id}/install", headers=headers,
        params={"source": "marketplace", "idempotency_key": "mkt-1"},
    )
    assert installed.status_code == 202, installed.text
    assert installed.json()["job_id"]
    assert client.post(
        f"/api/plugins/{plugin_id}/install", headers=headers,
        params={"source": "elsewhere"},
    ).status_code == 400
    assert client.post(
        f"/api/plugins/{plugin_id}/install", headers=headers,
        params={"version_id": str(uuid.uuid4())},
    ).status_code == 404


def test_rejected_and_withdrawn_never_listed(client, account, headers):
    plugin_id, _ = _register_plugin(client, headers, key="acme.reject")

    rejected = _submit(client, headers, plugin_id, note="nope")
    _decide(client, headers, rejected["id"], "rejected", note="quality")
    assert rejected["id"]

    # 驳回的提交不进目录、不能发布、不能撤回。
    assert client.get(
        "/api/plugin-marketplace/listings", headers=headers,
    ).json() == []
    assert client.post(
        f"/api/plugin-marketplace/submissions/{rejected['id']}/publish",
        headers=headers,
    ).status_code == 400
    assert client.post(
        f"/api/plugin-marketplace/submissions/{rejected['id']}/withdraw",
        headers=headers,
    ).status_code == 400

    # 撤回未终结的提交：状态 withdrawn，仍不进目录。
    fresh = _submit(client, headers, plugin_id)
    withdrawn = client.post(
        f"/api/plugin-marketplace/submissions/{fresh['id']}/withdraw",
        headers=headers,
    )
    assert withdrawn.status_code == 200, withdrawn.text
    assert withdrawn.json()["status"] == "withdrawn"
    assert client.get(
        "/api/plugin-marketplace/listings", headers=headers,
    ).json() == []

    # 撤回后可以再次提交（产生新的提交行）。
    resubmitted = _submit(client, headers, plugin_id)
    assert resubmitted["id"] != fresh["id"]
    assert resubmitted["status"] == "submitted"


# ---------------------------------------------------------------------------
# 权限与隔离
# ---------------------------------------------------------------------------

def test_non_admin_cannot_submit_decide_publish(client, account, headers):
    plugin_id, _ = _register_plugin(client, headers, key="acme.admin")
    peer = _peer_headers(account["user"]["tenant_id"])

    # 非管理员：提交 / 审核队列 403。
    assert client.post(
        "/api/plugin-marketplace/submissions", headers=peer,
        json={"plugin_id": plugin_id},
    ).status_code == 403
    assert client.get(
        "/api/plugin-marketplace/submissions", headers=peer,
    ).status_code == 403

    # 管理员建提交，非管理员决策 / 发布 403。
    submission = _submit(client, headers, plugin_id)
    assert client.post(
        f"/api/plugin-marketplace/submissions/{submission['id']}/decision",
        headers=peer, json={"decision": "approved"},
    ).status_code == 403
    assert client.post(
        f"/api/plugin-marketplace/submissions/{submission['id']}/publish",
        headers=peer,
    ).status_code == 403

    # 非管理员仍可浏览目录（读开放）。
    assert client.get(
        "/api/plugin-marketplace/listings", headers=peer,
    ).status_code == 200


def test_cross_tenant_visibility_and_public_listings(client, account, headers):
    other = register_account("Plugin Market Other Tenant")
    other_headers = {
        "Authorization": f"Bearer {issue_token(other['user']['id'], other['user']['tenant_id'])}",
    }

    # tenant 可见性：其他租户看不到目录、详情 404、提交不可寻址。
    plugin_id, _ = _register_plugin(client, headers, key="acme.tenantonly")
    submission = _submit(client, headers, plugin_id)
    _decide(client, headers, submission["id"], "approved")
    _publish(client, headers, submission["id"])
    assert client.get(
        "/api/plugin-marketplace/listings", headers=other_headers,
    ).json() == []

    listing_id = client.get(
        "/api/plugin-marketplace/listings", headers=headers,
    ).json()[0]["id"]
    assert client.get(
        f"/api/plugin-marketplace/listings/{listing_id}",
        headers=other_headers,
    ).status_code == 404
    assert client.post(
        f"/api/plugin-marketplace/submissions/{submission['id']}/decision",
        headers=other_headers, json={"decision": "approved"},
    ).status_code == 404
    assert client.post(
        f"/api/plugin-marketplace/submissions/{submission['id']}/withdraw",
        headers=other_headers,
    ).status_code == 404

    # public 可见性：其他租户能看到该条目。
    plugin_public, _ = _register_plugin(client, headers, key="acme.pub3")
    public_submission = _submit(client, headers, plugin_public)
    _decide(client, headers, public_submission["id"], "approved")
    _publish(client, headers, public_submission["id"], visibility="public")

    other_listings = client.get(
        "/api/plugin-marketplace/listings", headers=other_headers,
    ).json()
    assert [item["title"] for item in other_listings] == ["Market Demo"]
    assert other_listings[0]["visibility"] == "public"
    assert other_listings[0]["published"] is True

    # 非法 visibility → 400。
    third, _ = _register_plugin(client, headers, key="acme.badvis")
    third_submission = _submit(client, headers, third)
    _decide(client, headers, third_submission["id"], "approved")
    assert client.post(
        f"/api/plugin-marketplace/submissions/{third_submission['id']}/publish",
        headers=headers, params={"visibility": "secret"},
    ).status_code == 400


def test_get_submission_and_unknown_ids(client, account, headers):
    plugin_id, _ = _register_plugin(client, headers, key="acme.404")
    assert client.get(
        "/api/plugin-marketplace/submissions/" + str(uuid.uuid4()),
        headers=headers,
    ).status_code == 404
    assert client.get(
        "/api/plugin-marketplace/listings/" + str(uuid.uuid4()),
        headers=headers,
    ).status_code == 404
    # 提交不存在的插件 → 404。
    assert client.post(
        "/api/plugin-marketplace/submissions", headers=headers,
        json={"plugin_id": str(uuid.uuid4())},
    ).status_code == 404
    # 版本必须属于该插件。
    _, version_id = _register_plugin(client, headers, key="acme.404b")
    assert client.post(
        "/api/plugin-marketplace/submissions", headers=headers,
        json={"plugin_id": plugin_id, "version_id": version_id},
    ).status_code == 404
