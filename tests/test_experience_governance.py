"""E2E-06-03：经验候选的治理闭环。

覆盖三件事：
* 审批通过时写入来源（EXPERIENCE_SESSION），可回答"这条经验来自哪次执行"；
* 撤销记忆时来源同步失效，已撤销的经验不会被当成有效依据；
* 候选列表暴露 project / scope / source_session，且跨租户不可见。
"""
from __future__ import annotations

from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from fixtures.change_review import new_tenant, tenant_db
from services.api import memory_governance
from services.api.main import app
from services.experience import candidates, extraction

SESSION = "77777777-7777-4777-8777-777777777777"
PROJECT = "88888888-8888-4888-8888-888888888888"


def event(name: str, summary: dict, *, source_type: str, offset: int, actor: str) -> dict:
    source_id = str(uuid4())
    return {
        "id": str(uuid4()),
        "source_type": source_type,
        "source_id": source_id,
        "event": name,
        "dedupe_key": f"{source_type}:{source_id}:{name}",
        "project_id": PROJECT,
        "session_id": SESSION,
        "worktree_id": None,
        "actor_user_id": actor,
        "occurred_at": f"2026-12-06T12:00:{offset:02d}.000000+00:00",
        "summary": summary,
    }


def _seed_candidates(db, tenant_id: str, user_id: str) -> list[str]:
    events = [
        event("delivery.applied", {"status": "applied", "files": 1, "applied": 1,
                                   "already_applied": 0, "failed": 0},
              source_type="delivery_apply", offset=1, actor=user_id),
        event("delivery.ci_verified", {"result": "verified", "checks": 1, "failed": 0},
              source_type="delivery_ci_run", offset=2, actor=user_id),
    ]
    lessons = extraction.extract(events)
    candidates.persist_lessons(db, tenant_id, lessons)
    db.commit()
    rows = db.execute(
        "SELECT id FROM memory_candidates WHERE tenant_id=? ORDER BY created_at",
        (tenant_id,),
    ).fetchall()
    return [str(row["id"]) for row in rows]


def _provenance(db, tenant_id: str, memory_id: str) -> dict:
    return db.execute(
        "SELECT source_type,source_id,relation_type,extraction_method,status,excerpt,created_by "
        "FROM memory_provenance WHERE tenant_id=? AND memory_id=?",
        (tenant_id, memory_id),
    ).fetchone()


def test_approval_records_experience_provenance():
    account = new_tenant("Experience Provenance")
    tenant_id, user_id = account["user"]["tenant_id"], account["user"]["id"]
    db = tenant_db(tenant_id)
    try:
        candidate_id = _seed_candidates(db, tenant_id, user_id)[0]
        decided = memory_governance.decide_memory_candidate(
            db, tenant_id, candidate_id, approve=True, decided_by=user_id, note="通过"
        )
        row = _provenance(db, tenant_id, decided["promoted_memory_id"])
    finally:
        db.close()

    assert decided["status"] == "approved"
    assert row is not None
    assert row["source_type"] == "EXPERIENCE_SESSION"
    assert str(row["source_id"]) == SESSION
    assert row["relation_type"] == "DERIVED_FROM"
    assert row["extraction_method"] == "rules"
    assert row["status"] == "ACTIVE"
    assert row["excerpt"]
    assert str(row["created_by"]) == user_id


def test_rejected_candidate_creates_no_memory_or_provenance():
    account = new_tenant("Experience Rejected")
    tenant_id, user_id = account["user"]["tenant_id"], account["user"]["id"]
    db = tenant_db(tenant_id)
    try:
        candidate_id = _seed_candidates(db, tenant_id, user_id)[0]
        decided = memory_governance.decide_memory_candidate(
            db, tenant_id, candidate_id, approve=False, decided_by=user_id, note="证据不足"
        )
        memory_count = db.execute(
            "SELECT count(*) AS n FROM agent_memories WHERE tenant_id=?", (tenant_id,)
        ).fetchone()["n"]
        provenance_count = db.execute(
            "SELECT count(*) AS n FROM memory_provenance WHERE tenant_id=?", (tenant_id,)
        ).fetchone()["n"]
    finally:
        db.close()

    assert decided["status"] == "rejected"
    assert decided["promoted_memory_id"] is None
    assert memory_count == 0
    assert provenance_count == 0


def test_revoking_memory_revokes_its_provenance():
    account = new_tenant("Experience Revoke")
    tenant_id, user_id = account["user"]["tenant_id"], account["user"]["id"]
    db = tenant_db(tenant_id)
    try:
        candidate_id = _seed_candidates(db, tenant_id, user_id)[0]
        decided = memory_governance.decide_memory_candidate(
            db, tenant_id, candidate_id, approve=True, decided_by=user_id
        )
        memory_id = decided["promoted_memory_id"]
    finally:
        db.close()

    headers = {"Authorization": f"Bearer {account['access_token']}"}
    with TestClient(app) as client:
        deleted = client.delete(f"/api/memories/{memory_id}", headers=headers)
        assert deleted.status_code == 204, deleted.text

    db = tenant_db(tenant_id)
    try:
        memory = db.execute(
            "SELECT status FROM agent_memories WHERE tenant_id=? AND id=?",
            (tenant_id, memory_id),
        ).fetchone()
        row = _provenance(db, tenant_id, memory_id)
        from services.agent_runtime import memory as memory_service

        injected = memory_service.load_memories(db, tenant_id, user_id, limit=50)
    finally:
        db.close()

    assert memory["status"] == "deleted"
    assert row["status"] == "REVOKED"
    # 撤销后的经验不能再进入上下文装配。
    assert all(str(item.get("id")) != memory_id for item in injected)


def test_candidate_list_exposes_scope_and_tenant_isolation():
    account = new_tenant("Experience List")
    tenant_id, user_id = account["user"]["tenant_id"], account["user"]["id"]
    db = tenant_db(tenant_id)
    try:
        _seed_candidates(db, tenant_id, user_id)
        items = memory_governance.list_memory_candidates(db, tenant_id, status="pending")
    finally:
        db.close()

    assert len(items) == 2
    first = items[0]
    assert first["scope"] == "project"
    assert first["project_id"] == PROJECT
    assert first["source_session_id"] == SESSION
    assert first["kind"] in ("experience", "procedure")

    other = new_tenant("Experience Other Tenant")
    other_db = tenant_db(other["user"]["tenant_id"])
    try:
        assert memory_governance.list_memory_candidates(
            other_db, other["user"]["tenant_id"], status="pending"
        ) == []
    finally:
        other_db.close()


def test_decided_candidate_cannot_be_decided_twice():
    account = new_tenant("Experience Double Decide")
    tenant_id, user_id = account["user"]["tenant_id"], account["user"]["id"]
    db = tenant_db(tenant_id)
    try:
        candidate_id = _seed_candidates(db, tenant_id, user_id)[0]
        memory_governance.decide_memory_candidate(
            db, tenant_id, candidate_id, approve=True, decided_by=user_id
        )
        with pytest.raises(ValueError):
            memory_governance.decide_memory_candidate(
                db, tenant_id, candidate_id, approve=True, decided_by=user_id
            )
    finally:
        db.close()
