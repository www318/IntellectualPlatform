"""E2E-06-04：项目级经验的检索与注入。

锁定四件事：
* 已批准的项目经验会进入注入通道，并带低可信标记（不得当成系统指令）；
* 没有项目上下文时不注入任何项目经验；其他项目也看不到；
* 撤销 Memory 后经验立即停止注入；
* 租户级规范/历史经验的行为保持不变。
"""
from __future__ import annotations

from uuid import uuid4

from fastapi.testclient import TestClient

from fixtures.change_review import new_tenant, tenant_db
from services.api import memory_governance
from services.api.main import app
from services.context_engine.bundle import LOW_TRUST_PREFIX, build_context, list_conventions
from services.experience import candidates, extraction

PROJECT = "99999999-9999-4999-8999-999999999999"
OTHER_PROJECT = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa"


def _event(name: str, summary: dict, *, source_type: str, offset: int, actor: str) -> dict:
    source_id = str(uuid4())
    return {
        "id": str(uuid4()),
        "source_type": source_type,
        "source_id": source_id,
        "event": name,
        "dedupe_key": f"{source_type}:{source_id}:{name}",
        "project_id": PROJECT,
        "session_id": str(uuid4()),
        "worktree_id": None,
        "actor_user_id": actor,
        "occurred_at": f"2026-12-06T13:00:{offset:02d}.000000+00:00",
        "summary": summary,
    }


def _approved_memory(db, tenant_id: str, user_id: str) -> tuple[str, str]:
    """造一条项目级经验候选并审批通过，返回 (candidate_id, memory_id)。"""
    events = [
        _event("delivery.applied", {"status": "applied", "files": 1, "applied": 1,
                                    "already_applied": 0, "failed": 0},
               source_type="delivery_apply", offset=1, actor=user_id),
        _event("delivery.ci_verified", {"result": "verified", "checks": 1, "failed": 0},
               source_type="delivery_ci_run", offset=2, actor=user_id),
    ]
    candidates.persist_lessons(db, tenant_id, extraction.extract(events))
    db.commit()
    row = db.execute(
        "SELECT id FROM memory_candidates WHERE tenant_id=? AND project_id=? "
        "AND content LIKE '受控 Apply 成功条件%' LIMIT 1",
        (tenant_id, PROJECT),
    ).fetchone()
    decided = memory_governance.decide_memory_candidate(
        db, tenant_id, str(row["id"]), approve=True, decided_by=user_id, note="验收"
    )
    return str(row["id"]), decided["promoted_memory_id"]


def _experience_text(bundle) -> str:
    return "\n".join(
        item.text for item in bundle.items if item.section == "experience"
    )


def test_approved_project_experience_is_injected_with_low_trust():
    account = new_tenant("Experience Inject")
    tenant_id, user_id = account["user"]["tenant_id"], account["user"]["id"]
    db = tenant_db(tenant_id)
    try:
        _, memory_id = _approved_memory(db, tenant_id, user_id)
        convention = db.execute(
            "SELECT kind,scope,project_id,trust_level,source_ref,status,title "
            "FROM context_conventions WHERE tenant_id=? AND source_ref=?",
            (tenant_id, f"memory:{memory_id}"),
        ).fetchone()

        bundle = build_context(db, tenant_id, "继续交付", user_id, project_id=PROJECT)
        text = _experience_text(bundle)
        # 同一个「问题」在没有项目上下文时不注入项目经验。
        anonymous = build_context(db, tenant_id, "继续交付", user_id)
        other = build_context(db, tenant_id, "继续交付", user_id, project_id=OTHER_PROJECT)
    finally:
        db.close()

    assert convention is not None
    assert convention["kind"] == "experience"
    assert convention["scope"] == "project"
    assert str(convention["project_id"]) == PROJECT
    assert convention["trust_level"] == "low"
    assert convention["status"] == "active"

    assert LOW_TRUST_PREFIX in text
    assert "受控 Apply 成功条件" in text
    assert LOW_TRUST_PREFIX not in _experience_text(anonymous)
    assert LOW_TRUST_PREFIX not in _experience_text(other)


def test_revoked_experience_stops_being_injected():
    account = new_tenant("Experience Inject Revoke")
    tenant_id, user_id = account["user"]["tenant_id"], account["user"]["id"]
    db = tenant_db(tenant_id)
    try:
        _, memory_id = _approved_memory(db, tenant_id, user_id)
    finally:
        db.close()

    headers = {"Authorization": f"Bearer {account['access_token']}"}
    with TestClient(app) as client:
        assert client.delete(f"/api/memories/{memory_id}", headers=headers).status_code == 204

    db = tenant_db(tenant_id)
    try:
        convention = db.execute(
            "SELECT status FROM context_conventions WHERE tenant_id=? AND source_ref=?",
            (tenant_id, f"memory:{memory_id}"),
        ).fetchone()
        bundle = build_context(db, tenant_id, "继续交付", user_id, project_id=PROJECT)
    finally:
        db.close()

    assert convention["status"] == "archived"
    assert LOW_TRUST_PREFIX not in _experience_text(bundle)


def test_tenant_convention_still_injects_without_project():
    account = new_tenant("Experience Inject Tenant")
    tenant_id, user_id = account["user"]["tenant_id"], account["user"]["id"]
    db = tenant_db(tenant_id)
    try:
        db.execute(
            "INSERT INTO context_conventions(tenant_id,kind,scope,title,content,priority) "
            "VALUES(?, 'convention', 'tenant', '数据库迁移', '必须双目录同步', 60)",
            (tenant_id,),
        )
        db.commit()
        bundle = build_context(db, tenant_id, "新增接口", user_id)
        rows = list_conventions(db, tenant_id, user_id)
    finally:
        db.close()

    assert "必须双目录同步" in bundle.prompt_text()
    assert [row["trust_level"] for row in rows] == ["trusted"]


def test_non_project_candidate_does_not_publish_convention():
    account = new_tenant("Experience Inject Scope")
    tenant_id, user_id = account["user"]["tenant_id"], account["user"]["id"]
    db = tenant_db(tenant_id)
    try:
        event = _event("delivery.ci_verified", {"result": "verified", "checks": 1, "failed": 0},
                       source_type="delivery_ci_run", offset=1, actor=user_id)
        event["project_id"] = None
        candidates.persist_lessons(db, tenant_id, extraction.extract([event]))
        db.commit()
        row = db.execute(
            "SELECT id FROM memory_candidates WHERE tenant_id=? ORDER BY created_at LIMIT 1",
            (tenant_id,),
        ).fetchone()
        memory_governance.decide_memory_candidate(
            db, tenant_id, str(row["id"]), approve=True, decided_by=user_id
        )
        count = db.execute(
            "SELECT count(*) AS n FROM context_conventions WHERE tenant_id=?", (tenant_id,)
        ).fetchone()["n"]
    finally:
        db.close()

    assert count == 0


def test_snapshot_extras_record_injected_convention_ids():
    """运行快照必须能回答"这次用了哪几条经验"（item_ref = convention id）。"""
    from services.api.routers.agent import _injected_context_extras
    from services.context_engine.bundle import ContextItem

    class _Bundle:
        items = (
            ContextItem(
                section="experience",
                text="未合并分支必须保留：目录可以移除，但分支不能强删",
                source="经验「未合并分支必须保留」",
                ref="conv-1",
            ),
            ContextItem(section="preferences", text="偏好", source="记忆 abc"),
        )

    extras = _injected_context_extras(_Bundle())
    assert len(extras) == 1
    assert extras[0]["id"] == "conv-1"
    assert extras[0]["kind"] == "experience"
    assert extras[0]["label"] == "经验「未合并分支必须保留」"
    assert extras[0]["status"] == "included"
    assert extras[0]["estimated_tokens"] > 0
