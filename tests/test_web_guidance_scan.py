"""Web guidance scan HTTP API: report shape, auth, validation and Tauri hint."""
from __future__ import annotations

from conftest import register_account


def _headers(account: dict) -> dict:
    return {"Authorization": f"Bearer {account['access_token']}"}


def test_scan_requires_login_and_returns_full_report():
    from fastapi.testclient import TestClient

    from services.api.main import app

    account = register_account("Guidance Scan Tenant")
    files = [
        {
            "path": "web/src/Card.tsx",
            "content": '<div class="card" onclick="select()">Open</div>',
        }
    ]

    with TestClient(app) as client:
        assert client.post("/api/guidance/scan", json={"files": files}).status_code == 401

        response = client.post(
            "/api/guidance/scan", headers=_headers(account), json={"files": files}
        )
        assert response.status_code == 200
        body = response.json()
        for key in ("release_id", "environment", "scanned", "summary", "findings", "limits"):
            assert key in body
        assert body["environment"] == "web"
        assert body["limits"]
        assert set(body["scanned"]) == {"files", "code_blocks", "chars"}
        assert set(body["summary"]) >= {"error", "warning", "info"}
        assert body["findings"]
        finding = body["findings"][0]
        for key in ("rule_id", "kind", "severity", "guide_slug", "guide_hash", "file",
                    "line", "excerpt", "message", "fix_hint"):
            assert key in finding
        assert finding["rule_id"] == "a11y.clickable-div"
        assert finding["file"] == "web/src/Card.tsx"


def test_scan_validates_files():
    from fastapi.testclient import TestClient

    from services.api.main import app

    account = register_account("Guidance Scan Validation Tenant")

    with TestClient(app) as client:
        headers = _headers(account)
        assert client.post(
            "/api/guidance/scan", headers=headers, json={"files": []}
        ).status_code == 422
        assert client.post(
            "/api/guidance/scan",
            headers=headers,
            json={"files": [{"path": "a.tsx", "content": "x" * 200_001}]},
        ).status_code == 422


def test_scan_marks_tauri_environment_and_accepts_native_dialog():
    from fastapi.testclient import TestClient

    from services.api.main import app

    account = register_account("Guidance Scan Tauri Tenant")
    native_dialog = (
        '<dialog open>\n  <form method="dialog"><button>OK</button></form>\n</dialog>\n'
    )

    with TestClient(app) as client:
        response = client.post(
            "/api/guidance/scan",
            headers=_headers(account),
            json={
                "files": [{"path": "web/index.html", "content": native_dialog}],
                "environment": "tauri-macos",
            },
        )
        assert response.status_code == 200
        body = response.json()
        assert body["environment"] == "tauri-macos"
        assert "WebView" in body["limits"]
        assert body["findings"] == []
