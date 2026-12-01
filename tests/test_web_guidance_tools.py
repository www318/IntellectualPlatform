"""Web guidance builtin tools: tool definitions, search, retrieve limits and verify."""
from __future__ import annotations

import asyncio
from pathlib import Path

from conftest import TEST_DATABASE_URL, register_account
from services.api import database
from services.guidance import corpus
from services.guidance.tools import run_tool

ROOT = Path(__file__).resolve().parents[1]
VENDOR = ROOT / "tests/fixtures/web_guidance/offline-2026-12-01"

GUIDANCE_TOOLS = ("web_guidance_retrieve", "web_guidance_search", "web_guidance_verify")


def _import_corpus() -> dict:
    from scripts.import_web_guidance import import_snapshot, load_snapshot

    corpus.clear_cache()
    summary = import_snapshot(TEST_DATABASE_URL, load_snapshot(VENDOR))
    corpus.clear_cache()
    return summary


def _enable_tenant(db, tenant_id: str) -> None:
    db.execute(
        "INSERT INTO guidance_tenant_settings(tenant_id, enabled) VALUES(?, TRUE) "
        "ON CONFLICT (tenant_id) DO UPDATE SET enabled=TRUE",
        (tenant_id,),
    )
    db.commit()


def _tool(tenant_id: str, name: str, arguments: dict, *, state: dict | None = None,
          emit=None) -> dict:
    db = database.connect(tenant_id)
    try:
        return asyncio.run(
            run_tool(
                name,
                arguments,
                db=db,
                tenant_id=tenant_id,
                run_id="run-test",
                emit=emit,
                state=state,
            )
        )
    finally:
        db.close()


def test_tool_definitions_are_seeded_but_not_bound():
    account = register_account("Guidance Tools Tenant")
    tenant_id = account["user"]["tenant_id"]

    db = database.connect(tenant_id)
    try:
        rows = db.execute(
            "SELECT name, version, transport, risk_level, description, input_schema_json "
            "FROM tool_definitions WHERE tenant_id=? AND name LIKE 'web_guidance_%' ORDER BY name",
            (tenant_id,),
        ).fetchall()
        assert [row["name"] for row in rows] == list(GUIDANCE_TOOLS)
        for row in rows:
            assert row["version"] == "1.0.0"
            assert row["transport"] == "builtin"
            assert row["risk_level"] == "LOW"
            assert row["description"]
        search = next(row for row in rows if row["name"] == "web_guidance_search")
        assert '"additionalProperties":false' in search["input_schema_json"].replace(" ", "")

        bindings = db.execute(
            "SELECT count(*) AS total FROM agent_tool_bindings b "
            "JOIN tool_definitions d ON d.id=b.tool_id AND d.tenant_id=b.tenant_id "
            "WHERE b.tenant_id=? AND d.name LIKE 'web_guidance_%'",
            (tenant_id,),
        ).fetchone()
        assert int(bindings["total"]) == 0
    finally:
        db.close()


def test_search_and_retrieve_then_retrieve_limit(monkeypatch):
    account = register_account("Guidance Tools Run Tenant")
    tenant_id = account["user"]["tenant_id"]
    summary = _import_corpus()
    monkeypatch.setenv("IPX_GUIDANCE_ENABLED", "true")

    db = database.connect(tenant_id)
    try:
        _enable_tenant(db, tenant_id)
    finally:
        db.close()

    events: list[dict] = []

    async def emit(event: dict) -> None:
        events.append(event)

    state = {"retrieve_count": 0}
    search = _tool(
        tenant_id,
        "web_guidance_search",
        {"query": "用 React 实现一个确认弹窗", "technologies": ["react"], "environment": "web"},
        state=state,
        emit=emit,
    )
    assert search["reason"] == "ok"
    assert search["release_id"] == summary["release_id"]
    assert search["release_commit"] == "offline-2026-12-01"
    assert search["matches"]
    first = search["matches"][0]
    assert first["slug"] and first["snippet"] and first["content_hash"]
    assert "body" not in first
    for key in ("queried_terms", "excluded", "elapsed_ms"):
        assert key in search

    retrieved = _tool(tenant_id, "web_guidance_retrieve", {"slug": first["slug"]},
                      state=state, emit=emit)
    assert retrieved["slug"] == first["slug"]
    assert retrieved["release_id"] == summary["release_id"]
    assert retrieved["body"]
    assert retrieved["content_hash"] == first["content_hash"]
    assert retrieved["truncated"] is False
    assert retrieved["omitted_chars"] == 0
    for key in ("title", "fallback", "tags", "technologies", "source_url"):
        assert key in retrieved

    assert len(events) == 1
    assert events[0]["type"] == "guidance.retrieve"
    assert events[0]["slug"] == first["slug"]
    assert events[0]["release_id"] == summary["release_id"]
    assert events[0]["content_hash"] == retrieved["content_hash"]
    assert isinstance(events[0]["chars"], int)
    assert "body" not in events[0]

    for _ in range(2):
        more = _tool(tenant_id, "web_guidance_retrieve", {"slug": first["slug"]}, state=state)
        assert more["body"]

    blocked = _tool(tenant_id, "web_guidance_retrieve", {"slug": first["slug"]}, state=state)
    assert blocked == {"error": "retrieve_limit_reached", "retryable": False}
    assert state["retrieve_count"] == 3

    truncated = _tool(
        tenant_id,
        "web_guidance_retrieve",
        {"slug": first["slug"], "max_chars": 10},
        state={"retrieve_count": 0},
    )
    assert truncated["truncated"] is True
    assert truncated["omitted_chars"] > 0
    assert truncated["body"].endswith("…")


def test_invalid_arguments_and_missing_targets_return_structured_errors(monkeypatch):
    account = register_account("Guidance Tools Error Tenant")
    tenant_id = account["user"]["tenant_id"]
    _import_corpus()
    monkeypatch.setenv("IPX_GUIDANCE_ENABLED", "true")

    db = database.connect(tenant_id)
    try:
        _enable_tenant(db, tenant_id)
    finally:
        db.close()

    state = {"retrieve_count": 0}
    too_short = _tool(tenant_id, "web_guidance_search", {"query": "x"}, state=state)
    assert too_short["error"] == "invalid_query" and too_short["detail"]

    bad_environment = _tool(
        tenant_id, "web_guidance_search", {"query": "弹窗", "environment": "browser"}, state=state
    )
    assert bad_environment["error"] == "invalid_environment"

    bad_limit = _tool(tenant_id, "web_guidance_search", {"query": "弹窗", "limit": 11}, state=state)
    assert bad_limit["error"] == "invalid_limit"

    bad_technologies = _tool(
        tenant_id,
        "web_guidance_search",
        {"query": "弹窗", "technologies": ["x"] * 11},
        state=state,
    )
    assert bad_technologies["error"] == "invalid_technologies"

    missing_slug = _tool(tenant_id, "web_guidance_retrieve", {}, state=state)
    assert missing_slug["error"] == "invalid_slug"

    bad_max_chars = _tool(tenant_id, "web_guidance_retrieve", {"slug": "a", "max_chars": 0},
                          state=state)
    assert bad_max_chars["error"] == "invalid_max_chars"

    unknown_slug = _tool(tenant_id, "web_guidance_retrieve", {"slug": "no-such-guide"},
                         state={"retrieve_count": 0})
    assert unknown_slug == {"error": "guide_not_found"}

    unknown_release = _tool(
        tenant_id,
        "web_guidance_retrieve",
        {"slug": "native-dialog-and-top-layer", "release_id": "not-a-uuid"},
        state={"retrieve_count": 0},
    )
    assert unknown_release == {"error": "release_not_found"}

    no_files = _tool(tenant_id, "web_guidance_verify", {"files": []}, state=state)
    assert no_files["error"] == "invalid_files"

    too_many_files = _tool(
        tenant_id, "web_guidance_verify", {"files": [{"path": "a.html", "content": ""}] * 11},
        state=state,
    )
    assert too_many_files["error"] == "invalid_files"

    oversized = _tool(
        tenant_id,
        "web_guidance_verify",
        {"files": [{"path": "a.html", "content": "x" * 200_001}]},
        state=state,
    )
    assert oversized["error"] == "invalid_files"

    verify_result = _tool(
        tenant_id,
        "web_guidance_verify",
        {"files": [{"path": "a.html", "content": "<div onclick=\"x\"></div>"}]},
        state=state,
    )
    assert isinstance(verify_result, dict)
    assert verify_result.get("error") in {None, "verify_unavailable"}


def test_search_is_skipped_when_switches_off_or_release_missing(monkeypatch):
    account = register_account("Guidance Tools Switch Tenant")
    tenant_id = account["user"]["tenant_id"]

    monkeypatch.setenv("IPX_GUIDANCE_ENABLED", "false")
    disabled = _tool(tenant_id, "web_guidance_search", {"query": "弹窗"})
    assert disabled == {"matches": [], "reason": "disabled"}

    monkeypatch.setenv("IPX_GUIDANCE_ENABLED", "true")
    # 租户开关未开启等同于全关。
    tenant_off = _tool(tenant_id, "web_guidance_search", {"query": "弹窗"})
    assert tenant_off == {"matches": [], "reason": "disabled"}

    db = database.connect(tenant_id)
    try:
        _enable_tenant(db, tenant_id)
    finally:
        db.close()

    # 开关打开但没有导入任何 release。
    no_release = _tool(tenant_id, "web_guidance_search", {"query": "弹窗"})
    assert no_release == {"matches": [], "reason": "no_release"}
