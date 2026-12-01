"""Web guidance HTTP API: status, releases, settings, search and guide detail."""
from __future__ import annotations

import uuid
from pathlib import Path

from conftest import TEST_DATABASE_URL, issue_token, register_account
from services.api import database
from services.guidance import corpus

ROOT = Path(__file__).resolve().parents[1]
VENDOR = ROOT / "tests/fixtures/web_guidance/offline-2026-12-01"


def _headers(account: dict) -> dict:
    return {"Authorization": f"Bearer {account['access_token']}"}


def _import_corpus() -> dict:
    from scripts.import_web_guidance import import_snapshot, load_snapshot

    corpus.clear_cache()
    summary = import_snapshot(TEST_DATABASE_URL, load_snapshot(VENDOR))
    corpus.clear_cache()
    return summary


def _member_token(tenant_id: str) -> str:
    user_id = str(uuid.uuid4())
    db = database.connect(tenant_id)
    try:
        db.execute(
            "INSERT INTO users(id,tenant_id,email,display_name,password_hash) "
            "VALUES(?,?,?,'Member','h')",
            (user_id, tenant_id, f"member-{user_id[:8]}@example.test"),
        )
        db.commit()
    finally:
        db.close()
    return issue_token(user_id, tenant_id)


def test_guidance_requires_login_and_admin_for_management_routes():
    from fastapi.testclient import TestClient

    from services.api.main import app

    account = register_account("Guidance Auth Tenant")
    member = {"Authorization": f"Bearer {_member_token(account['user']['tenant_id'])}"}

    with TestClient(app) as client:
        assert client.get("/api/guidance/status").status_code == 401
        assert client.post("/api/guidance/search", json={"query": "弹窗"}).status_code == 401

        assert client.get("/api/guidance/settings", headers=member).status_code == 403
        assert client.get("/api/guidance/releases", headers=member).status_code == 403
        assert client.patch(
            "/api/guidance/settings", headers=member, json={"enabled": True}
        ).status_code == 403

        status = client.get("/api/guidance/status", headers=_headers(account))
        assert status.status_code == 200
        body = status.json()
        assert body["tenant_enabled"] is False
        assert body["master_enabled"] is False
        assert body["skill_present"] is True
        assert body["skill_enabled"] is False
        assert body["search_limit"] == 3
        assert body["budget_chars"] == 5000


def test_search_returns_matches_and_keeps_backend_queries_quiet(monkeypatch):
    from fastapi.testclient import TestClient

    from services.api.main import app

    account = register_account("Guidance Search Tenant")
    _import_corpus()
    monkeypatch.setenv("IPX_GUIDANCE_ENABLED", "true")

    with TestClient(app) as client:
        enabled = client.patch(
            "/api/guidance/settings", headers=_headers(account), json={"enabled": True}
        )
        assert enabled.status_code == 200

        response = client.post(
            "/api/guidance/search",
            headers=_headers(account),
            json={
                "query": "用 React 实现一个确认弹窗",
                "technologies": ["react"],
                "environment": "web",
                "paths": ["web/src/components/ConfirmDialog.tsx"],
            },
        )
        assert response.status_code == 200
        body = response.json()
        assert body["reason"] == "ok"
        assert body["release_id"]
        assert body["release_commit"] == "offline-2026-12-01"
        assert "dialog" in body["queried_terms"]
        assert body["matches"]
        first = body["matches"][0]
        assert first["slug"] and first["snippet"] and first["content_hash"]
        assert isinstance(body["excluded"], int)
        assert isinstance(body["elapsed_ms"], int)

        backend = client.post(
            "/api/guidance/search",
            headers=_headers(account),
            json={"query": "解释 PostgreSQL 索引"},
        )
        assert backend.status_code == 200
        payload = backend.json()
        assert payload["reason"] == "ok"
        assert isinstance(payload["matches"], list)
        assert all("slug" in match for match in payload["matches"])
        for key in ("release_id", "queried_terms", "excluded", "elapsed_ms"):
            assert key in payload

        too_short = client.post(
            "/api/guidance/search", headers=_headers(account), json={"query": "  "}
        )
        assert too_short.status_code == 422
        assert too_short.json()["detail"] == "query must contain at least 2 characters"


def test_guide_detail_truncates_and_reports_missing_guides():
    from fastapi.testclient import TestClient

    from services.api.main import app

    account = register_account("Guidance Guide Tenant")
    _import_corpus()

    with TestClient(app) as client:
        headers = _headers(account)
        full = client.get("/api/guidance/guides/native-dialog-and-top-layer", headers=headers)
        assert full.status_code == 200
        body = full.json()
        assert body["title"]
        assert isinstance(body["truncated"], bool)
        assert body["truncated"] is False
        assert body["omitted_chars"] == 0
        assert body["safety_flags"] == []
        for key in ("source_url", "content_hash", "tags", "technologies", "environments",
                    "applies_to", "baseline"):
            assert key in body

        short = client.get(
            "/api/guidance/guides/native-dialog-and-top-layer",
            headers=headers,
            params={"max_chars": 100},
        )
        assert short.status_code == 200
        assert short.json()["truncated"] is True
        assert short.json()["omitted_chars"] > 0
        assert short.json()["body"].endswith("…")

        missing = client.get("/api/guidance/guides/no-such-guide", headers=headers)
        assert missing.status_code == 404
        assert missing.json()["detail"] == "Guide not found in release"

        missing_release = client.get(
            "/api/guidance/guides/native-dialog-and-top-layer",
            headers=headers,
            params={"release_id": str(uuid.uuid4())},
        )
        assert missing_release.status_code == 404
        assert missing_release.json()["detail"] == "Guidance release not found"


def test_settings_patch_pins_release_and_gates_search(monkeypatch):
    from fastapi.testclient import TestClient

    from services.api.main import app

    account = register_account("Guidance Settings Tenant")
    summary = _import_corpus()
    release_id = summary["release_id"]
    monkeypatch.setenv("IPX_GUIDANCE_ENABLED", "true")

    with TestClient(app) as client:
        headers = _headers(account)

        defaults = client.get("/api/guidance/settings", headers=headers)
        assert defaults.status_code == 200
        assert defaults.json() == {
            "enabled": False,
            "pinned_release_id": None,
            "search_limit": 3,
            "budget_chars": 5000,
        }

        patched = client.patch(
            "/api/guidance/settings",
            headers=headers,
            json={
                "enabled": True,
                "pinned_release_id": release_id,
                "search_limit": 4,
                "budget_chars": 8000,
            },
        )
        assert patched.status_code == 200
        expected = {
            "enabled": True,
            "pinned_release_id": release_id,
            "search_limit": 4,
            "budget_chars": 8000,
        }
        assert patched.json() == expected
        assert client.get("/api/guidance/settings", headers=headers).json() == expected

        status = client.get("/api/guidance/status", headers=headers).json()
        assert status["tenant_enabled"] is True
        assert status["effective_release_id"] == release_id
        assert status["guide_count"] == 8
        assert status["releases_count"] == 1

        missing = client.patch(
            "/api/guidance/settings",
            headers=headers,
            json={"pinned_release_id": str(uuid.uuid4())},
        )
        assert missing.status_code == 404
        assert missing.json()["detail"] == "Guidance release not found"

        assert client.patch("/api/guidance/settings", headers=headers, json={}).status_code == 422

        disabled = client.patch(
            "/api/guidance/settings", headers=headers, json={"enabled": False}
        )
        assert disabled.status_code == 200
        assert disabled.json()["pinned_release_id"] == release_id

        result = client.post(
            "/api/guidance/search",
            headers=headers,
            json={"query": "用 React 实现一个确认弹窗"},
        )
        assert result.status_code == 200
        assert result.json() == {
            "matches": [],
            "reason": "disabled",
            "release_id": None,
            "queried_terms": [],
            "excluded": 0,
            "elapsed_ms": 0,
        }


def test_guidance_routes_are_in_openapi():
    from services.api.main import app

    paths = app.openapi()["paths"]
    for path in (
        "/api/guidance/status",
        "/api/guidance/releases",
        "/api/guidance/settings",
        "/api/guidance/search",
        "/api/guidance/guides/{slug}",
    ):
        assert path in paths
