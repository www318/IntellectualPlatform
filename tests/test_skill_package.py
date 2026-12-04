"""本地 SKILL.md 技能包：解析、路径校验与导入接口。"""
from __future__ import annotations

import uuid

import pytest

from services.api import database, skill_package


def test_preview_parses_frontmatter_and_manifest():
    parsed = skill_package.preview([
        {
            "path": "SKILL.md",
            "content": "---\nname: code-review\ndisplay_name: 代码审查\n"
                       "description: 检查变更中的正确性\nversion: 2\n---\n\n先读变更，再给结论。",
        },
        {"path": "references/checklist.md", "content": "- 正确性\n- 测试"},
    ])
    assert parsed["valid"] is True, parsed["errors"]
    assert parsed["name"] == "code-review"
    assert parsed["display_name"] == "代码审查"
    assert parsed["version"] == 2
    assert parsed["body"].startswith("先读变更")
    assert {item["path"] for item in parsed["files"]} == {"SKILL.md", "references/checklist.md"}
    assert parsed["package_digest"]


def test_preview_strips_single_top_level_directory():
    parsed = skill_package.preview([
        {"path": "code-review/SKILL.md", "content": "---\nname: code-review\n---\n\n正文"},
        {"path": "code-review/references/checklist.md", "content": "- 检查"},
    ])
    assert parsed["valid"] is True, parsed["errors"]
    assert {item["path"] for item in parsed["files"]} == {"SKILL.md", "references/checklist.md"}


@pytest.mark.parametrize(
    ("files", "expected"),
    [
        ([{"path": "README.md", "content": "x"}], "SKILL.md"),
        ([{"path": "../SKILL.md", "content": "---\nname: bad-name\n---\nx"}], ".."),
        ([{"path": "/etc/SKILL.md", "content": "---\nname: bad-name\n---\nx"}], "绝对路径"),
        (
            [
                {"path": "SKILL.md", "content": "---\nname: dup\n---\nx"},
                {"path": "SKILL.md", "content": "---\nname: dup\n---\nx"},
            ],
            "重复文件",
        ),
    ],
)
def test_preview_rejects_unsafe_package(files, expected):
    parsed = skill_package.preview(files)
    assert parsed["valid"] is False
    assert any(expected in error for error in parsed["errors"])


def test_preview_rejects_invalid_name_and_empty_body():
    parsed = skill_package.preview([
        {"path": "SKILL.md", "content": "---\nname: 中文名称\n---\n\n"},
    ])
    assert parsed["valid"] is False
    assert any("name" in error for error in parsed["errors"])
    assert any("正文" in error for error in parsed["errors"])


def _headers(account: dict) -> dict:
    return {"Authorization": f"Bearer {account['access_token']}"}


def _package(name: str) -> dict:
    return {
        "files": [
            {"path": "SKILL.md", "content": f"---\nname: {name}\ndescription: 导入测试\n---\n\n正文"},
            {"path": "references/a.md", "content": "参考"},
        ],
        "scope": "personal",
        "status": "draft",
    }


def test_preview_and_import_package_endpoint():
    from fastapi.testclient import TestClient

    from conftest import register_account
    from services.api.main import app

    account = register_account("Package Tenant")
    with TestClient(app) as client:
        preview = client.post(
            "/api/skills/package/preview",
            headers=_headers(account),
            json=_package("package-skill"),
        )
        assert preview.status_code == 200, preview.text
        assert preview.json()["valid"] is True

        imported = client.post(
            "/api/skills/package/import",
            headers=_headers(account),
            json=_package("package-skill"),
        )
        assert imported.status_code == 201, imported.text
        body = imported.json()
        assert body["skill"]["name"] == "package-skill"
        assert body["skill"]["status"] == "draft"
        assert body["skill"]["source"] == "imported"

        duplicate = client.post(
            "/api/skills/package/import",
            headers=_headers(account),
            json=_package("package-skill"),
        )
        assert duplicate.status_code == 409

        invalid = client.post(
            "/api/skills/package/import",
            headers=_headers(account),
            json={"files": [{"path": "../SKILL.md", "content": "---\nname: bad-name\n---\nx"}]},
        )
        assert invalid.status_code == 422


def test_member_can_import_personal_but_not_enterprise():
    from fastapi.testclient import TestClient

    from conftest import issue_token, register_account
    from services.api.main import app

    account = register_account("Package Role Tenant")
    tenant_id = account["user"]["tenant_id"]
    user_id = str(uuid.uuid4())
    db = database.connect(tenant_id)
    try:
        db.execute(
            "INSERT INTO users(id,tenant_id,email,display_name,password_hash) "
            "VALUES(?,?,'pkg-member@example.test','Pkg Member','h')",
            (user_id, tenant_id),
        )
        db.commit()
    finally:
        db.close()
    member = {"Authorization": f"Bearer {issue_token(user_id, tenant_id)}"}

    with TestClient(app) as client:
        personal = client.post(
            "/api/skills/package/import", headers=member, json=_package("member-skill"),
        )
        assert personal.status_code == 201, personal.text

        payload = _package("member-enterprise")
        payload["scope"] = "enterprise"
        denied = client.post("/api/skills/package/import", headers=member, json=payload)
        assert denied.status_code == 403
