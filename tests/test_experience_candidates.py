"""E2E-06-02b：经验 → pending 候选 → 人工审批晋升。

锁定四件事：
* 候选按项目作用域落库，kind 使用 V142 扩展后的词表；
* 同一条经验重复提取只产生一条候选（dedupe_hash = 规则指纹）；
* 没有 actor 的经验不落候选，只留在证据层；
* 审批通过后能真正晋升为 ``agent_memories``（新 kind 不会被约束挡住）。
"""
from __future__ import annotations

import json
from uuid import uuid4

from fastapi.testclient import TestClient

from fixtures.change_review import new_tenant, tenant_db
from services.api import memory_governance
from services.api.main import app
from services.experience import candidates, extraction, rules

SESSION = "55555555-5555-4555-8555-555555555555"
PROJECT = "66666666-6666-4666-8666-666666666666"


def event(name: str, summary: dict, *, source_type: str, offset: int, actor: str | None) -> dict:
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
        "occurred_at": f"2026-12-06T11:00:{offset:02d}.000000+00:00",
        "summary": summary,
    }


def _delivery_events(actor: str | None) -> list[dict]:
    return [
        event("delivery.applied", {"status": "applied", "files": 1, "applied": 1,
                                   "already_applied": 0, "failed": 0},
              source_type="delivery_apply", offset=1, actor=actor),
        event("delivery.ci_verified", {"result": "verified", "checks": 1, "failed": 0},
              source_type="delivery_ci_run", offset=2, actor=actor),
    ]


def _rows(db, tenant_id: str) -> list[dict]:
    return db.execute(
        "SELECT * FROM memory_candidates WHERE tenant_id=? ORDER BY created_at",
        (tenant_id,),
    ).fetchall()


def test_persist_creates_pending_project_scoped_candidates():
    account = new_tenant("Experience Candidates")
    tenant_id, user_id = account["user"]["tenant_id"], account["user"]["id"]
    db = tenant_db(tenant_id)
    try:
        lessons = extraction.extract(_delivery_events(user_id))
        counts = candidates.persist_lessons(db, tenant_id, lessons)
        db.commit()
        rows = _rows(db, tenant_id)
    finally:
        db.close()

    assert counts["lessons"] == len(lessons) == 2
    assert counts["inserted"] == 2
    assert counts["skipped_no_owner"] == 0
    kinds = sorted(row["kind"] for row in rows)
    assert kinds == ["experience", "experience"]
    first = rows[0]
    assert first["status"] == "pending"
    assert first["extractor"] == candidates.EXTRACTOR
    assert first["scope"] == "project"
    assert str(first["project_id"]) == PROJECT
    assert str(first["source_session_id"]) == SESSION
    assert str(first["user_id"]) == user_id
    assert first["content"].startswith("受控 Apply 成功条件：")
    assert 0.0 <= float(first["confidence"]) <= 1.0
    assert first["dedupe_hash"].strip() in {item.fingerprint for item in lessons}


def test_persist_is_idempotent_on_replay():
    account = new_tenant("Experience Candidates Replay")
    tenant_id, user_id = account["user"]["tenant_id"], account["user"]["id"]
    db = tenant_db(tenant_id)
    try:
        lessons = extraction.extract(_delivery_events(user_id))
        first = candidates.persist_lessons(db, tenant_id, lessons)
        db.commit()
        second = candidates.persist_lessons(db, tenant_id, lessons)
        db.commit()
        total = len(_rows(db, tenant_id))
    finally:
        db.close()

    assert first["inserted"] == 2
    assert second["inserted"] == 0
    assert second["duplicates"] == 2
    assert total == 2


def test_lessons_without_owner_stay_in_the_evidence_layer():
    account = new_tenant("Experience Candidates No Owner")
    tenant_id = account["user"]["tenant_id"]
    db = tenant_db(tenant_id)
    try:
        lessons = extraction.extract(_delivery_events(None))
        counts = candidates.persist_lessons(db, tenant_id, lessons)
        db.commit()
        rows = _rows(db, tenant_id)
    finally:
        db.close()

    assert counts["inserted"] == 0
    assert counts["skipped_no_owner"] == len(lessons) == 2
    assert rows == []


def test_approval_promotes_new_kind_into_agent_memories():
    account = new_tenant("Experience Promotion")
    tenant_id, user_id = account["user"]["tenant_id"], account["user"]["id"]
    db = tenant_db(tenant_id)
    try:
        lessons = extraction.extract(_delivery_events(user_id))
        candidates.persist_lessons(db, tenant_id, lessons)
        db.commit()
        row = _rows(db, tenant_id)[0]
        candidate_id = str(row["id"])

        decided = memory_governance.decide_memory_candidate(
            db, tenant_id, candidate_id, approve=True, decided_by=user_id, note="验收"
        )
        promoted = db.execute(
            "SELECT kind,content,status FROM agent_memories WHERE tenant_id=? AND id=?",
            (tenant_id, decided["promoted_memory_id"]),
        ).fetchone()
    finally:
        db.close()

    assert decided["status"] == "approved"
    assert decided["promoted_memory_id"]
    assert promoted["kind"] in ("experience", "procedure")
    assert promoted["status"] == "active"


def test_extract_api_persists_pending_candidates_idempotently():
    """06-09-01：经验提取有了服务入口，且重复调用幂等。"""
    account = new_tenant("Experience Extract API")
    tenant_id, user_id = account["user"]["tenant_id"], account["user"]["id"]
    db = tenant_db(tenant_id)
    try:
        for item in _delivery_events(user_id):
            db.execute(
                "INSERT INTO experience_events(id,tenant_id,source_type,source_id,event,dedupe_key,"
                "project_id,session_id,worktree_id,actor_user_id,payload,occurred_at) "
                "VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
                (
                    item["id"], tenant_id, item["source_type"], item["source_id"], item["event"],
                    item["dedupe_key"], item["project_id"], item["session_id"], item["worktree_id"],
                    item["actor_user_id"], json.dumps({"summary": item["summary"]}),
                    item["occurred_at"],
                ),
            )
        db.commit()
        before = _rows(db, tenant_id)
    finally:
        db.close()
    assert before == []

    headers = {"Authorization": f"Bearer {account['access_token']}"}
    with TestClient(app) as client:
        first = client.post(
            "/api/context/candidates/extract", headers=headers, json={"limit": 100},
        )
        assert first.status_code == 200, first.text
        counts = first.json()
        second = client.post(
            "/api/context/candidates/extract", headers=headers, json={"limit": 100},
        )
        assert second.status_code == 200, second.text

    assert counts["inserted"] == 2
    assert counts["skipped_no_owner"] == 0
    assert second.json()["inserted"] == 0
    assert second.json()["duplicates"] == 2
