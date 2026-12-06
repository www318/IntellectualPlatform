"""E2E-06-09：双轮学习闭环验收。

Task A：两条真实交付链 → 技能候选（提取/评测/发布）+ 经验候选（提取/审批）。
Task B：同项目的新 Run 必须同时曝光新技能并注入项目经验，并留下可追溯快照；
另一个项目的 Run 不得看到它们。

这里不调用外部模型：用确定性规划器 + 最小聊天客户端替身，
其余路径（事件落库、候选、发布、上下文装配、快照、效果聚合）都是真实代码。
"""
from __future__ import annotations

import asyncio
import json
from uuid import uuid4

from fastapi.testclient import TestClient

from fixtures.change_review import new_tenant, tenant_db
from services.api import database
from services.api.main import QueryRequest, app, execute_agent_run
from services.api.routers import agent as agent_router
from services.experience import publisher
from services.ingestion_worker import experience_jobs
from services.skill_learning import effectiveness as effectiveness_service

_PROJECT_STEPS = (
    ("delivery.applied", "delivery_apply",
     {"status": "applied", "files": 2, "applied": 2, "already_applied": 0, "failed": 0}),
    ("delivery.committed", "delivery_commit", {"status": "committed", "files": 2}),
    ("delivery.ci_verified", "delivery_ci_run", {"result": "verified", "checks": 2, "failed": 0}),
    ("delivery.merged", "delivery_merge", {"status": "merged", "files": 2, "target_branch": "main"}),
)


class _Reply:
    text = "受控交付已完成：确认授权 → Apply → Commit → CI → Merge。"
    model = "e2e-06-09-stub"
    prompt_tokens = 0
    completion_tokens = 0
    latency_ms = 1
    reasoning = ""


class _StubClient:
    """只实现 ``complete``，让运行走直接回答分支并保存上下文快照。"""

    model = "e2e-06-09-stub"

    def complete(self, messages, **kwargs):
        return _Reply()


def _seed_project(db, tenant_id: str, user_id: str, name: str) -> str:
    project_id = str(uuid4())
    db.execute(
        "INSERT INTO projects(id,tenant_id,name,slug,created_by) VALUES(?,?,?,?,?)",
        (project_id, tenant_id, name, f"e2e-{project_id[:8]}", user_id),
    )
    return project_id


def _seed_chain(db, tenant_id: str, user_id: str, project_id: str, session_id: str) -> None:
    for offset, (event, source_type, summary) in enumerate(_PROJECT_STEPS):
        payload = publisher.build_payload(
            tenant_id=tenant_id,
            source_type=source_type,
            source_id=str(uuid4()),
            event=event,
            summary=summary,
            project_id=project_id,
            session_id=session_id,
            actor_user_id=user_id,
            occurred_at=f"2026-12-06T10:00:{offset:02d}.000000+00:00",
        )
        assert experience_jobs.store_event(db, payload)


def _snapshot_skills(db, tenant_id: str, run_id: str) -> list[dict]:
    row = db.execute(
        "SELECT capability_snapshot_json FROM agent_runs WHERE tenant_id=? AND id=?",
        (tenant_id, run_id),
    ).fetchone()
    raw = row["capability_snapshot_json"] if row else None
    document = raw if isinstance(raw, dict) else json.loads(raw or "{}")
    return (document.get("skills") or []) if isinstance(document, dict) else []


def _snapshot_refs(db, tenant_id: str, run_id: str) -> set[str]:
    rows = db.execute(
        "SELECT i.item_ref FROM context_snapshot_items i "
        "JOIN context_snapshots s ON s.id=i.snapshot_id "
        "WHERE s.tenant_id=? AND s.run_id=?",
        (tenant_id, run_id),
    ).fetchall()
    return {row["item_ref"] for row in rows}


def test_two_round_learning_closed_loop(monkeypatch):
    monkeypatch.setenv("IPX_SKILLS_ENABLED", "true")
    monkeypatch.setenv("IPX_LEARNING_ENABLED", "true")
    # 规划器走确定性路径；聊天客户端只负责回答与快照，不参与规划。
    monkeypatch.setenv("IPX_PLANNER_MODE", "deterministic")
    monkeypatch.setattr(agent_router, "get_chat_client", lambda: _StubClient())

    account = new_tenant("Two Round Learning")
    tenant_id, user_id = account["user"]["tenant_id"], account["user"]["id"]
    headers = {"Authorization": f"Bearer {account['access_token']}"}

    db = tenant_db(tenant_id)
    try:
        project = _seed_project(db, tenant_id, user_id, "受控交付项目")
        other = _seed_project(db, tenant_id, user_id, "隔离项目")
        _seed_chain(db, tenant_id, user_id, project, str(uuid4()))
        _seed_chain(db, tenant_id, user_id, project, str(uuid4()))
        db.commit()
    finally:
        db.close()

    with TestClient(app) as client:
        # ---- Round 1：Task A 产出 ----
        extracted = client.post(
            "/api/learning/candidates/extract",
            headers=headers, json={"project_id": project, "limit": 100},
        )
        assert extracted.status_code == 200, extracted.text
        assert extracted.json()["candidates"] == 1
        assert extracted.json()["sources_added"] == 2

        candidates = client.get(
            "/api/learning/candidates", headers=headers,
            params={"project_id": project, "limit": 10},
        ).json()
        candidate = next(item for item in candidates if item["status"] == "pending")
        assert candidate["scope"] == "project"
        assert candidate["confidence"] >= 0.85

        evaluated = client.post(
            f"/api/learning/candidates/{candidate['id']}/evaluate", headers=headers,
        )
        assert evaluated.status_code == 200, evaluated.text
        assert evaluated.json()["status"] == "evaluated"

        published = client.post(
            f"/api/learning/candidates/{candidate['id']}/decision",
            headers=headers, json={"decision": "publish", "reason": "E2E-06-09 双轮验收"},
        )
        assert published.status_code == 200, published.text
        skill = published.json()["skill"]
        assert skill["scope"] == "project"

        experience = client.post(
            "/api/context/candidates/extract", headers=headers, json={"limit": 200},
        )
        assert experience.status_code == 200, experience.text
        assert experience.json()["inserted"] >= 1

        memories = client.get(
            "/api/context/candidates/memories", headers=headers,
            params={"status": "pending", "limit": 50},
        ).json()
        procedure = next(item for item in memories if "受控交付操作流程" in item["content"])
        approved = client.post(
            f"/api/context/candidates/memories/{procedure['id']}/decision",
            headers=headers, json={"approve": True, "note": "E2E-06-09 双轮验收"},
        )
        assert approved.status_code == 200, approved.text
        promoted_memory_id = approved.json()["promoted_memory_id"]
        assert promoted_memory_id

        # 经验审批必须落到一条项目级、低可信的规范上。
        check = tenant_db(tenant_id)
        try:
            conventions = check.execute(
                "SELECT id,trust_level,scope,project_id FROM context_conventions "
                "WHERE tenant_id=? AND project_id=? AND source_ref=?",
                (tenant_id, project, f"memory:{promoted_memory_id}"),
            ).fetchall()
            assert len(conventions) == 1
            convention_id = str(conventions[0]["id"])
            assert conventions[0]["trust_level"] == "low"
        finally:
            check.close()

        # ---- Round 2：Task B 真实注入 ----
        run_db = database.connect()
        database.set_tenant_context(run_db, tenant_id)
        try:
            run = asyncio.run(execute_agent_run(
                None,
                QueryRequest(
                    question="受控交付 apply commit ci merge 的完整步骤是什么？",
                    project_id=project,
                ),
                {"tenant": tenant_id, "sub": user_id},
                run_db,
            ))
            assert run["status"] == "completed"
            skills = _snapshot_skills(run_db, tenant_id, run["run_id"])
            assert [(item["id"], item["version"]) for item in skills] == [
                (skill["id"], skill["version"]),
            ]
            refs = _snapshot_refs(run_db, tenant_id, run["run_id"])
            assert convention_id in refs

            # 隔离反证：另一个项目的运行看不到同一批经验与技能。
            other_run = asyncio.run(execute_agent_run(
                None,
                QueryRequest(question="受控交付的步骤是什么？", project_id=other),
                {"tenant": tenant_id, "sub": user_id},
                run_db,
            ))
            assert _snapshot_skills(run_db, tenant_id, other_run["run_id"]) == []
            assert convention_id not in _snapshot_refs(run_db, tenant_id, other_run["run_id"])
        finally:
            run_db.close()

        # ---- 观察：效果接口只给曝光与结果，不给因果结论 ----
        observed = client.get(
            "/api/skills/effectiveness", headers=headers,
            params={"days": 30, "project_id": project, "skill_id": skill["id"]},
        )
        assert observed.status_code == 200, observed.text
        body = observed.json()
        entry = next(item for item in body["skills"] if item["skill_id"] == skill["id"])
        assert entry["exposures"] == 1
        assert body["attribution"]["causal_claim"] is False
        assert body["attribution"]["exposure_is_not_usage"] is True

        # 同租户、同窗口下另一个项目没有这条技能的曝光。
        isolation = database.connect()
        database.set_tenant_context(isolation, tenant_id)
        try:
            assert effectiveness_service.observe(
                isolation, tenant_id, project_id=other, skill_id=skill["id"],
            )["skills"] == []
        finally:
            isolation.close()
