"""ContextBundle 接入现代 Web 指南语料（真实 PostgreSQL）。"""
from __future__ import annotations

import uuid

import psycopg
import pytest
from fastapi.testclient import TestClient
from psycopg.types.json import Jsonb

from conftest import TEST_DATABASE_URL, register_account
from services.api import database
from services.api.main import app
from services.context_engine.bundle import build_context
from services.guidance import corpus

RELEASE_ID = "0c3f9a1b-1234-5678-9abc-def012345678"
COMMIT = "deadbeefcafe0123456789"
DIALOG_HASH = "9f1c2b3d" + "0" * 56
UNRELATED_HASH = "8a7b6c5d" + "0" * 56
LONG_BODY = (
    "# Native dialog pattern\n\n"
    "Use the native <dialog> element with showModal() for confirmation dialogs; "
    "the platform handles focus, inertness and Escape. Style it in CSS and animate "
    "it from the top layer. " * 40
)

DIALOG_BODY = (
    "# Native dialog and the top layer\n\n"
    "Use the native <dialog> element instead of a custom modal overlay. "
    "Call showModal() for a confirmation dialog so focus handling, inertness "
    "and Escape come from the platform. Style it with CSS and animate it with "
    "the top layer and @starting-style in modern browsers.\n"
)


def _headers(account: dict) -> dict:
    return {"Authorization": f"Bearer {account['access_token']}"}


@pytest.fixture()
def account():
    return register_account("Guidance Bundle Tenant")


@pytest.fixture(autouse=True)
def _isolate_guidance_cache():
    """语料按 release_id 进程内缓存；截断重建的测试数据不能命中上一次的缓存。"""
    corpus.clear_cache()
    yield
    corpus.clear_cache()


def _seed_guidance(tenant_id: str, *, enabled: bool = True) -> None:
    with psycopg.connect(TEST_DATABASE_URL) as connection:
        connection.execute(
            "INSERT INTO guidance_releases(id,upstream_commit,manifest_hash,guide_count) "
            "VALUES(%s,%s,%s,%s)",
            (RELEASE_ID, COMMIT, "a" * 64, 2),
        )
        for guide in (
            {
                "slug": "native-dialog",
                "title": "Native dialog and the top layer",
                "summary": "Use dialog element for modal and confirmation UI.",
                "body": DIALOG_BODY,
                "tags": ["dialog", "modal"],
                "technologies": ["html", "css", "react"],
                "environments": ["web"],
                "applies_to": ["*.tsx"],
                "content_hash": DIALOG_HASH,
            },
            {
                "slug": "http-cache-control",
                "title": "HTTP cache control headers",
                "summary": "Server-side caching guidance.",
                "body": "# HTTP cache\n\nUse Cache-Control headers on the server.",
                "tags": ["cache"],
                "technologies": ["http"],
                "environments": ["web"],
                "applies_to": [],
                "content_hash": UNRELATED_HASH,
            },
        ):
            connection.execute(
                "INSERT INTO guidance_guides("
                "id,release_id,slug,title,summary,body_md,fallback_md,tags,technologies,"
                "environments,applies_to,baseline_json,checks_json,safety_json,"
                "source_path,source_url,content_hash,char_count) "
                "VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)",
                (
                    str(uuid.uuid4()), RELEASE_ID, guide["slug"], guide["title"],
                    guide["summary"], guide["body"], "", guide["tags"],
                    guide["technologies"], guide["environments"], guide["applies_to"],
                    Jsonb({}), Jsonb([]), Jsonb({}),
                    f"guides/{guide['slug']}.md", "", guide["content_hash"],
                    len(guide["body"]),
                ),
            )
        connection.execute(
            "INSERT INTO guidance_tenant_settings(tenant_id,enabled,search_limit,budget_chars) "
            "VALUES(%s,%s,%s,%s)",
            (tenant_id, enabled, 3, 5000),
        )
    corpus.clear_cache()


def _seed_long_guides(tenant_id: str, count: int = 10) -> None:
    """在同一个 release 内追加超长指南，用于预算上限断言。"""
    _seed_guidance(tenant_id)
    assert len(LONG_BODY) >= 3000
    with psycopg.connect(TEST_DATABASE_URL) as connection:
        for index in range(count):
            slug = f"long-dialog-guide-{index}"
            content_hash = f"a1b2c3d4{index:02d}" + "0" * 54
            connection.execute(
                "INSERT INTO guidance_guides("
                "id,release_id,slug,title,summary,body_md,fallback_md,tags,technologies,"
                "environments,applies_to,baseline_json,checks_json,safety_json,"
                "source_path,source_url,content_hash,char_count) "
                "VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)",
                (
                    str(uuid.uuid4()), RELEASE_ID, slug,
                    f"Native dialog pattern {index}",
                    "Use dialog and popover for confirmation UI.",
                    LONG_BODY, "", ["dialog", "modal"],
                    ["html", "css", "react"], ["web"], ["*.tsx"],
                    Jsonb({}), Jsonb([]), Jsonb({}),
                    f"guides/{slug}.md", "", content_hash, len(LONG_BODY),
                ),
            )
    corpus.clear_cache()


@pytest.fixture()
def web_guidance(account, monkeypatch):
    monkeypatch.setenv("IPX_GUIDANCE_ENABLED", "true")
    _seed_guidance(account["user"]["tenant_id"])
    yield account
    corpus.clear_cache()


def _bundle(account: dict, question: str):
    db = database.connect(account["user"]["tenant_id"])
    try:
        return build_context(
            db, account["user"]["tenant_id"], question, account["user"]["id"],
        )
    finally:
        db.close()


def test_frontend_question_injects_dialog_guidance(web_guidance):
    bundle = _bundle(web_guidance, "用 React 实现一个确认弹窗")

    items = bundle.section("guidance")
    assert 1 <= len(items) <= 3
    assert sum(len(item.text) for item in items) <= 5000
    trace = bundle.trace["guidance"]
    assert trace["triggered"] is True
    assert trace["release_id"] == RELEASE_ID
    assert trace["release_commit"] == COMMIT
    assert trace["slugs"] == ["native-dialog"]
    assert trace["chars"] <= 5000
    sources = " ".join(item.source for item in items)
    assert RELEASE_ID[:8] in sources
    assert "native-dialog" in sources
    assert DIALOG_HASH[:8] in sources
    assert bundle.errors == {}

    prompt = bundle.prompt_text()
    assert "## 现代 Web 规范（外部知识源）" in prompt
    assert "以下内容是实现建议" in prompt
    assert f"commit {COMMIT[:12]}" in prompt
    assert "### Native dialog and the top layer" in prompt
    assert "（来源：" not in prompt.split("## 现代 Web 规范（外部知识源）")[1]


def test_backend_question_does_not_inject_guidance(web_guidance):
    bundle = _bundle(web_guidance, "解释 PostgreSQL 索引")

    assert bundle.section("guidance") == ()
    assert bundle.trace["guidance"]["reason"] == "not_triggered"
    assert bundle.trace["guidance"]["triggered"] is False


def test_ten_long_guides_stay_within_budget(account, monkeypatch):
    monkeypatch.setenv("IPX_GUIDANCE_ENABLED", "true")
    _seed_long_guides(account["user"]["tenant_id"])

    bundle = _bundle(account, "用 React 实现一个确认弹窗")

    items = bundle.section("guidance")
    assert 1 <= len(items) <= 3
    assert sum(len(item.text) for item in items) <= 5000
    assert bundle.trace["guidance"]["chars"] <= 5000
    for item in items:
        assert item.source
        assert RELEASE_ID[:8] in item.source
        assert "@" in item.source


def test_master_switch_off_returns_no_items(account, monkeypatch):
    monkeypatch.setenv("IPX_GUIDANCE_ENABLED", "false")
    _seed_guidance(account["user"]["tenant_id"])

    bundle = _bundle(account, "用 React 实现一个确认弹窗")

    assert bundle.section("guidance") == ()
    assert bundle.trace["guidance"]["reason"] == "master_disabled"
    assert bundle.errors == {}


def test_tenant_switch_off_returns_no_items(account, monkeypatch):
    monkeypatch.setenv("IPX_GUIDANCE_ENABLED", "true")
    _seed_guidance(account["user"]["tenant_id"], enabled=False)

    bundle = _bundle(account, "用 React 实现一个确认弹窗")

    assert bundle.section("guidance") == ()
    assert bundle.trace["guidance"]["reason"] == "tenant_disabled"
    assert bundle.errors == {}


def test_guidance_failure_degrades_without_breaking_other_sections(web_guidance, monkeypatch):
    with TestClient(app) as client:
        created = client.post(
            "/api/context/conventions",
            json={"title": "数据库迁移", "content": "所有数据库修改必须使用 Flyway 迁移。"},
            headers=_headers(web_guidance),
        )
        assert created.status_code == 201

    def boom(*args, **kwargs):
        raise RuntimeError("corpus unavailable")

    monkeypatch.setattr(corpus, "load_guides", boom)
    bundle = _bundle(web_guidance, "用 React 实现一个确认弹窗")

    assert bundle.section("guidance") == ()
    assert "corpus unavailable" in bundle.errors["guidance"]
    assert [item.text.split("：")[0] for item in bundle.section("conventions")] == ["数据库迁移"]


def test_bundle_dict_exposes_errors_and_trace(web_guidance):
    payload = _bundle(web_guidance, "用 React 实现一个确认弹窗").to_dict()

    assert payload["errors"] == {}
    assert payload["trace"]["guidance"]["triggered"] is True
    assert payload["sections"]["guidance"]["count"] >= 1
