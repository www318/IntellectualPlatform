"""Registry 集成：项目作用域与 required_tools 兼容性（E2E-06-05-06）。"""
from __future__ import annotations

import json
import uuid

from services.agent_runtime import capabilities
from services.api import database


def _headers(account: dict) -> dict:
    return {"Authorization": f"Bearer {account['access_token']}"}


def _project(db, tenant_id: str, user_id: str, name: str) -> str:
    project_id = str(uuid.uuid4())
    db.execute(
        "INSERT INTO projects(id,tenant_id,name,slug,created_by) VALUES(?,?,?,?,?)",
        (project_id, tenant_id, name, f"p-{uuid.uuid4().hex[:8]}", user_id),
    )
    db.commit()
    return project_id


def _insert_skill(
    db, tenant_id: str, user_id: str, *, name: str, scope: str = "enterprise",
    project_id: str | None = None, manifest: dict | None = None, status: str = "published",
) -> str:
    skill_id = str(uuid.uuid4())
    db.execute(
        "INSERT INTO skill_definitions("
        "id,tenant_id,name,description,content,enabled,scope,project_id,status,source,"
        "manifest_json,created_by) VALUES(?,?,?,?,?,TRUE,?,?,?,'manual',?,?)",
        (
            skill_id, tenant_id, name, name, f"# {name}\n\n步骤正文。", scope, project_id,
            status, json.dumps(manifest or {}, ensure_ascii=False), user_id,
        ),
    )
    db.execute(
        "INSERT INTO skill_versions("
        "id,tenant_id,skill_id,version,name,description,content,enabled,scope,project_id,"
        "status,source,change_note,created_by,content_hash,validation_status"
        ") VALUES(?,?,?,1,?,?,?,TRUE,?,?,'published','manual','test',?,?, 'passed')",
        (
            str(uuid.uuid4()), tenant_id, skill_id, name, name, f"# {name}\n\n步骤正文。",
            scope, project_id, user_id, "0" * 64,
        ),
    )
    db.commit()
    return skill_id


def test_project_scope_is_resolved_per_run(monkeypatch):
    monkeypatch.setenv("IPX_SKILLS_ENABLED", "true")
    from conftest import register_account

    account = register_account("Skill Project Scope")
    tenant_id, user_id = account["user"]["tenant_id"], account["user"]["id"]
    db = database.connect(tenant_id)
    try:
        project_a = _project(db, tenant_id, user_id, "Project A")
        project_b = _project(db, tenant_id, user_id, "Project B")
        skill_id = _insert_skill(
            db, tenant_id, user_id, name="project-a-delivery", scope="project",
            project_id=project_a,
        )
        selection = {"mode": "explicit", "skill_ids": [skill_id]}

        inside = capabilities.resolve_skills(
            db, tenant_id, user_id=user_id, selection=selection, project_id=project_a,
        )
        outside = capabilities.resolve_skills(
            db, tenant_id, user_id=user_id, selection=selection, project_id=project_b,
        )
        no_project = capabilities.resolve_skills(
            db, tenant_id, user_id=user_id, selection=selection,
        )
    finally:
        db.close()

    assert inside["selected"] == [skill_id]
    assert outside["selected"] == []
    assert no_project["selected"] == []
    denied = next(item for item in outside["items"] if item["id"] == skill_id)
    assert any(reason["code"] == "scope_denied" for reason in denied["reasons"])


def test_required_tools_missing_blocks_skill_and_never_grants_tools(monkeypatch):
    monkeypatch.setenv("IPX_SKILLS_ENABLED", "true")
    from conftest import register_account

    account = register_account("Skill Tool Policy")
    tenant_id, user_id = account["user"]["tenant_id"], account["user"]["id"]
    db = database.connect(tenant_id)
    try:
        agent_id = db.execute(
            "SELECT id FROM agent_definitions WHERE tenant_id=? ORDER BY name LIMIT 1",
            (tenant_id,),
        ).fetchone()["id"]
        skill_id = _insert_skill(
            db, tenant_id, user_id, name="needs-ghost-tool",
            manifest={"required_tools": ["ghost_tool"]},
        )
        selection = {"mode": "explicit", "skill_ids": [skill_id]}
        resolved = capabilities.resolve_capabilities(
            db, tenant_id, user_id, agent_id=agent_id,
            selection=selection, question="执行需要 ghost_tool 的流程",
        )
    finally:
        db.close()

    item = next(entry for entry in resolved["skills"]["items"] if entry["id"] == skill_id)
    assert item["status"] == "unavailable"
    assert any(
        reason["code"] == "missing_tools" for reason in item["reasons"]
    )
    assert resolved["skills"]["selected"] == []
    assert resolved["skills"]["selected_skills"] == []
    # 技能不能把未绑定的工具带进能力目录。
    assert "ghost_tool" not in {tool["name"] for tool in resolved["tools"]}


def test_archived_skill_is_not_selectable(monkeypatch):
    monkeypatch.setenv("IPX_SKILLS_ENABLED", "true")
    from conftest import register_account

    account = register_account("Skill Archive")
    tenant_id, user_id = account["user"]["tenant_id"], account["user"]["id"]
    db = database.connect(tenant_id)
    try:
        skill_id = _insert_skill(
            db, tenant_id, user_id, name="archived-skill", status="archived",
        )
        resolved = capabilities.resolve_skills(
            db, tenant_id, user_id=user_id,
            selection={"mode": "explicit", "skill_ids": [skill_id]},
        )
    finally:
        db.close()

    assert resolved["selected"] == []
    item = next(entry for entry in resolved["items"] if entry["id"] == skill_id)
    assert any(reason["code"] == "archived" for reason in item["reasons"])
