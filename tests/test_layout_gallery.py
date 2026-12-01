"""布局画廊：发布、租户隔离、搜索排序、收藏幂等、安装计数与删除权限。"""
from __future__ import annotations

import time
import uuid


def _headers(account: dict) -> dict:
    return {"Authorization": f"Bearer {account['access_token']}"}


def _document(tabs=("workspace", "tasks"), *, inspector=False, terminal=True) -> dict:
    return {
        "schemaVersion": 1,
        "presetId": "custom",
        "center": {"tabs": [{"id": panel, "panel": panel} for panel in tabs], "activeTabId": tabs[0]},
        "right": {"inspectorVisible": inspector},
        "bottom": {"terminalOpen": terminal},
        "updatedAt": "2026-01-01T00:00:00Z",
    }


def _publish(client, account: dict, name: str, **document) -> dict:
    response = client.post(
        "/api/layout-gallery",
        headers=_headers(account),
        json={"name": name, "summary": "整窗布局", "document": _document(**document)},
    )
    assert response.status_code == 201, response.text
    return response.json()


def test_publish_list_and_fetch_layout():
    from fastapi.testclient import TestClient

    from conftest import register_account
    from services.api.main import app

    account = register_account("Gallery Tenant")
    with TestClient(app) as client:
        created = _publish(client, account, "Delivery Wall", tabs=("projects", "artifacts"))
        assert created["name"] == "Delivery Wall"
        assert created["owned"] is True
        assert created["starred"] is False
        assert created["install_count"] == 0
        assert created["document"]["center"]["tabs"][0]["panel"] == "projects"

        listing = client.get("/api/layout-gallery", headers=_headers(account)).json()
        assert listing["total"] == 1
        assert [item["name"] for item in listing["items"]] == ["Delivery Wall"]

        hit = client.get("/api/layout-gallery?query=Delivery", headers=_headers(account)).json()
        assert hit["total"] == 1
        miss = client.get("/api/layout-gallery?query=zzz", headers=_headers(account)).json()
        assert miss == {"items": [], "total": 0}

        fetched = client.get(f"/api/layout-gallery/{created['id']}", headers=_headers(account))
        assert fetched.status_code == 200
        assert fetched.json()["id"] == created["id"]


def test_publish_rejects_invalid_documents():
    from fastapi.testclient import TestClient

    from conftest import register_account
    from services.api.main import app

    account = register_account("Gallery Validation Tenant")
    cases = {
        "missing version": {"center": {"tabs": [{"panel": "tasks"}]}},
        "no tabs": {**_document(), "center": {"tabs": []}},
        "unknown view": _document(tabs=("not-a-view",)),
        "duplicate view": _document(tabs=("tasks", "tasks")),
        "bad inspector": {**_document(), "right": {"inspectorVisible": "yes"}},
        "too many tabs": _document(tabs=("workspace", "tasks", "inbox", "teams", "models",
                                         "agents", "knowledge", "mcp", "skills")),
    }
    with TestClient(app) as client:
        for label, document in cases.items():
            response = client.post(
                "/api/layout-gallery",
                headers=_headers(account),
                json={"name": label, "document": document},
            )
            assert response.status_code == 422, f"{label}: {response.text}"


def test_layout_gallery_is_tenant_scoped():
    from fastapi.testclient import TestClient

    from conftest import register_account
    from services.api.main import app

    owner = register_account("Gallery Owner Tenant")
    stranger = register_account("Gallery Stranger Tenant")
    with TestClient(app) as client:
        created = _publish(client, owner, "Private Wall")
        assert client.get("/api/layout-gallery", headers=_headers(stranger)).json()["total"] == 0
        assert client.get(
            f"/api/layout-gallery/{created['id']}", headers=_headers(stranger),
        ).status_code == 404
        assert client.post(
            f"/api/layout-gallery/{created['id']}/install", headers=_headers(stranger),
        ).status_code == 404


def test_star_is_idempotent_and_unstar_removes_it():
    from fastapi.testclient import TestClient

    from conftest import register_account
    from services.api.main import app

    account = register_account("Gallery Star Tenant")
    with TestClient(app) as client:
        created = _publish(client, account, "Starred Wall")
        first = client.post(f"/api/layout-gallery/{created['id']}/star", headers=_headers(account))
        second = client.post(f"/api/layout-gallery/{created['id']}/star", headers=_headers(account))
        assert first.json() == {"starred": True, "star_count": 1}
        assert second.json() == {"starred": True, "star_count": 1}
        listing = client.get("/api/layout-gallery", headers=_headers(account)).json()
        assert listing["items"][0]["starred"] is True
        assert listing["items"][0]["star_count"] == 1

        assert client.delete(
            f"/api/layout-gallery/{created['id']}/star", headers=_headers(account),
        ).json() == {"starred": False, "star_count": 0}
        assert client.delete(
            f"/api/layout-gallery/{created['id']}/star", headers=_headers(account),
        ).json() == {"starred": False, "star_count": 0}


def test_install_increments_and_sort_order():
    from fastapi.testclient import TestClient

    from conftest import register_account
    from services.api.main import app

    account = register_account("Gallery Sort Tenant")
    with TestClient(app) as client:
        older = _publish(client, account, "Popular Wall")
        time.sleep(0.02)
        newer = _publish(client, account, "Fresh Wall")

        for _ in range(3):
            client.post(f"/api/layout-gallery/{older['id']}/install", headers=_headers(account))
        installed = client.post(f"/api/layout-gallery/{older['id']}/install", headers=_headers(account))
        assert installed.json() == {"install_count": 4}

        popular = client.get(
            "/api/layout-gallery?sort=popular", headers=_headers(account),
        ).json()["items"]
        assert [item["id"] for item in popular] == [older["id"], newer["id"]]

        fresh = client.get("/api/layout-gallery?sort=new", headers=_headers(account)).json()["items"]
        assert [item["id"] for item in fresh] == [newer["id"], older["id"]]


def test_delete_allows_owner_and_admin_only():
    from fastapi.testclient import TestClient

    from conftest import issue_token, register_account
    from services.api import database
    from services.api.main import app

    owner = register_account("Gallery Delete Tenant")
    peer_id = str(uuid.uuid4())
    tenant_id = owner["user"]["tenant_id"]
    db = database.connect(tenant_id)
    try:
        db.execute(
            "INSERT INTO users(id,tenant_id,email,display_name,password_hash) "
            "VALUES(?,?,'gallery-peer@example.test','Peer','h')",
            (peer_id, tenant_id),
        )
        db.commit()
    finally:
        db.close()
    peer = {"access_token": issue_token(peer_id, tenant_id)}

    with TestClient(app) as client:
        created = _publish(client, owner, "Owned Wall")
        assert client.delete(
            f"/api/layout-gallery/{created['id']}", headers=_headers(peer),
        ).status_code == 403

        peer_layout = _publish(client, peer, "Peer Wall")
        # 管理员可以删除成员的布局，普通成员不能删除别人的布局。
        assert client.delete(
            f"/api/layout-gallery/{peer_layout['id']}", headers=_headers(owner),
        ).status_code == 204
        assert client.delete(
            f"/api/layout-gallery/{created['id']}", headers=_headers(owner),
        ).status_code == 204
        assert client.get("/api/layout-gallery", headers=_headers(owner)).json()["total"] == 0
