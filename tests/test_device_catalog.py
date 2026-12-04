"""§6.5 设备目录上报：修订、登记、移除、路由与身份校验。"""
from __future__ import annotations

import pytest

from services.agent_runtime import device_catalog
from services.api import database


@pytest.fixture(autouse=True)
def _device_secret(monkeypatch):
    monkeypatch.setenv("IPX_INTERNAL_HMAC_SECRET", "test-device-catalog-secret")


def _headers(account: dict) -> dict:
    return {"Authorization": f"Bearer {account['access_token']}"}


def _device(client, account: dict) -> tuple[str, dict]:
    response = client.post(
        "/api/devices",
        headers=_headers(account),
        json={
            "name": "Catalog Device",
            "platform": "macos",
            "workspace": "/tmp/workspace",
            "capabilities": ["local_read_file"],
        },
    )
    assert response.status_code == 201, response.text
    device = response.json()
    approved = client.post(f"/api/devices/{device['id']}/approve", headers=_headers(account))
    assert approved.status_code == 200, approved.text
    credentials = {
        "X-Device-Tenant": account["user"]["tenant_id"],
        "X-Device-Id": device["id"],
        "X-Device-Token": device["token"],
    }
    return device["id"], credentials


def test_call_device_tool_forwards_route_and_pins_the_device(monkeypatch):
    from services.agent_runtime import device_tools

    captured: dict = {}

    class Response:
        status_code = 200

        @staticmethod
        def json():
            return {"result": {"ok": True}, "device_id": "device-1"}

    def fake_post(url, json, headers, timeout):
        captured["url"] = url
        captured["json"] = json
        return Response()

    monkeypatch.setattr(device_tools.httpx, "post", fake_post)
    route = {
        "device_id": "device-1",
        "local_service_id": "files",
        "remote_name": "read_file",
        "revision": 3,
        "schema_digest": "digest",
    }
    result = device_tools.call_device_tool(
        "tenant", "device_abc_files_read", {"path": "/tmp"}, route=route,
    )
    assert result == {"ok": True}
    assert captured["json"]["route"] == route
    assert captured["json"]["device_id"] == "device-1"


def _catalog(revision: int, *tools: tuple[str, str]) -> dict:
    return {
        "revision": revision,
        "services": [
            {
                "local_service_id": "files",
                "tools": [
                    {
                        "remote_name": remote,
                        "description": f"{remote} via local MCP",
                        "input_schema": {
                            "type": "object",
                            "properties": {"path": {"type": "string"}},
                        },
                        "risk_level": "LOW",
                    }
                    for remote in tools
                ],
            }
        ],
    }


def _tool_rows(tenant_id: str, names: list[str]) -> dict[str, dict]:
    db = database.connect(tenant_id)
    try:
        rows = db.execute(
            "SELECT id,name,enabled,transport,remote_name FROM tool_definitions "
            f"WHERE tenant_id=? AND name IN ({','.join('?' for _ in names)})",
            (tenant_id, *names),
        ).fetchall()
        return {str(row["name"]): dict(row) for row in rows}
    finally:
        db.close()


def test_publish_catalog_registers_tools_and_route():
    from fastapi.testclient import TestClient

    from conftest import register_account
    from services.api.main import app

    account = register_account("Catalog Tenant")
    tenant_id = account["user"]["tenant_id"]
    with TestClient(app) as client:
        device_id, credentials = _device(client, account)
        read_name = f"device_{device_id[:8]}_files_read_file"
        published = client.post(
            f"/api/devices/{device_id}/tool-catalog",
            headers=credentials,
            json=_catalog(1, "read_file"),
        )
        assert published.status_code == 200, published.text
        body = published.json()
        assert body["revision"] == 1
        assert body["added"] == [read_name]

        snapshot = client.get(
            f"/api/devices/{device_id}/tool-catalog", headers=_headers(account),
        )
        assert snapshot.status_code == 200, snapshot.text
        view = snapshot.json()
        assert view["revision"] == 1
        assert view["tools"][0]["name"] == read_name
        assert view["tools"][0]["local_service_id"] == "files"

    rows = _tool_rows(tenant_id, [read_name])
    assert rows[read_name]["enabled"] is True
    assert rows[read_name]["transport"] == "device"

    db = database.connect(tenant_id)
    try:
        route = device_catalog.route_for_tool(
            db, tenant_id, str(rows[read_name]["id"]),
        )
    finally:
        db.close()
    assert route is not None
    assert route["device_id"] == device_id
    assert route["local_service_id"] == "files"
    assert route["remote_name"] == "read_file"
    assert route["revision"] == 1


def test_new_revision_removes_missing_tools_and_blocks_stale_revision():
    from fastapi.testclient import TestClient

    from conftest import register_account
    from services.api.main import app

    account = register_account("Catalog Revision Tenant")
    tenant_id = account["user"]["tenant_id"]
    with TestClient(app) as client:
        device_id, credentials = _device(client, account)
        read_name = f"device_{device_id[:8]}_files_read_file"
        list_name = f"device_{device_id[:8]}_files_list_dir"
        first = client.post(
            f"/api/devices/{device_id}/tool-catalog",
            headers=credentials, json=_catalog(1, "read_file"),
        )
        assert first.status_code == 200, first.text

        second = client.post(
            f"/api/devices/{device_id}/tool-catalog",
            headers=credentials, json=_catalog(2, "list_dir"),
        )
        assert second.status_code == 200, second.text
        body = second.json()
        assert body["added"] == [list_name]
        assert body["removed"] == [read_name]

        stale = client.post(
            f"/api/devices/{device_id}/tool-catalog",
            headers=credentials, json=_catalog(1, "read_file"),
        )
        assert stale.status_code == 409
        assert stale.json()["detail"]["code"] == "STALE_REVISION"

    rows = _tool_rows(tenant_id, [read_name, list_name])
    assert rows[read_name]["enabled"] is False
    assert rows[list_name]["enabled"] is True


def test_catalog_rejects_invalid_payload_and_wrong_identity():
    from fastapi.testclient import TestClient

    from conftest import register_account
    from services.api.main import app

    account = register_account("Catalog Reject Tenant")
    other = register_account("Catalog Other Tenant")
    with TestClient(app) as client:
        device_id, credentials = _device(client, account)

        traversal = _catalog(1, "../escape")
        rejected = client.post(
            f"/api/devices/{device_id}/tool-catalog",
            headers=credentials, json=traversal,
        )
        assert rejected.status_code == 422

        spoofed = {**credentials, "X-Device-Tenant": other["user"]["tenant_id"]}
        unauthorized = client.post(
            f"/api/devices/{device_id}/tool-catalog",
            headers=spoofed, json=_catalog(1, "read_file"),
        )
        assert unauthorized.status_code == 401

        mismatch = client.post(
            "/api/devices/" + "00000000-0000-0000-0000-000000000000" + "/tool-catalog",
            headers=credentials, json=_catalog(1, "read_file"),
        )
        assert mismatch.status_code == 403

        client.delete(f"/api/devices/{device_id}", headers=_headers(account))
        revoked = client.post(
            f"/api/devices/{device_id}/tool-catalog",
            headers=credentials, json=_catalog(1, "read_file"),
        )
        assert revoked.status_code == 403
