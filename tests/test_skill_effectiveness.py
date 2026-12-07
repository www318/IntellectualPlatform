"""Skill 效果观察指标与归因边界（E2E-06-07）。"""
from __future__ import annotations

import json
import uuid
from datetime import UTC, datetime, timedelta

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


def _run(
    db,
    tenant_id: str,
    user_id: str,
    agent_id: str,
    *,
    status: str,
    skill: dict | None = None,
    tokens: int = 100,
    tool_error: bool = False,
    approvals: int = 0,
    days_ago: int = 1,
    project_id: str | None = None,
) -> str:
    run_id = str(uuid.uuid4())
    created = datetime.now(UTC) - timedelta(days=days_ago)
    updated = created + timedelta(seconds=10)
    db.execute(
        "INSERT INTO agent_runs("
        "id,tenant_id,user_id,agent_id,project_id,question,status,answer,created_at,updated_at,"
        "approval_count,capability_snapshot_json"
        ") VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
        (
            run_id, tenant_id, user_id, agent_id, project_id, "效果观察", status, "",
            created, updated, approvals,
            json.dumps({"skills": [skill] if skill else []}, ensure_ascii=False),
        ),
    )
    db.execute(
        "INSERT INTO execution_runs(id,tenant_id,kind,status,subject_id,created_by,created_at) "
        "VALUES(?,?,'agent',?,?,?,?)",
        (run_id, tenant_id, status, run_id, user_id, created),
    )
    db.execute(
        "INSERT INTO agent_run_steps("
        "id,tenant_id,run_id,step_index,tool_name,status,arguments_json,result_json,created_at"
        ") VALUES(?,?,?,1,'shell',?,'{}','{}',?)",
        (
            str(uuid.uuid4()), tenant_id, run_id,
            "failed" if tool_error else "completed", created,
        ),
    )
    db.execute(
        "INSERT INTO model_usage("
        "id,tenant_id,purpose,model,prompt_tokens,completion_tokens,latency_ms,status,run_id,created_at"
        ") VALUES(?,?,'answer','test',?,?,10,'ok',?,?)",
        (str(uuid.uuid4()), tenant_id, tokens, 0, run_id, created),
    )
    db.commit()
    return run_id


def test_effectiveness_reports_exposure_and_baseline_without_causal_claim():
    from fastapi.testclient import TestClient

    from conftest import register_account
    from services.api.main import app

    account = register_account("Skill Effectiveness")
    tenant_id, user_id = account["user"]["tenant_id"], account["user"]["id"]
    db = database.connect(tenant_id)
    try:
        project_id = _project(db, tenant_id, user_id, "Effectiveness Project")
        agent_id = db.execute(
            "SELECT id FROM agent_definitions WHERE tenant_id=? ORDER BY name LIMIT 1",
            (tenant_id,),
        ).fetchone()["id"]
        skill = {
            "id": "11111111-1111-1111-1111-111111111111",
            "name": "controlled-delivery",
            "version": 1,
            "content_digest": "a" * 16,
            "pinned": False,
        }
        for index in range(6):
            _run(
                db, tenant_id, user_id, agent_id,
                status="completed" if index < 4 else "failed",
                skill=skill, tokens=100, tool_error=index >= 4, project_id=project_id,
            )
        for index in range(6):
            _run(
                db, tenant_id, user_id, agent_id,
                status="completed" if index < 3 else "failed",
                tokens=200, project_id=project_id,
            )
        _run(db, tenant_id, user_id, agent_id, status="running", skill=skill, tokens=100,
             project_id=project_id)
        # 第二条技能样本不足，不能给出比率。
        weak = {
            "id": "22222222-2222-2222-2222-222222222222",
            "name": "rare-skill", "version": 1, "content_digest": "b" * 16,
        }
        for index in range(2):
            _run(
                db, tenant_id, user_id, agent_id, status="completed",
                skill=weak, tokens=50, project_id=project_id,
            )
        now = datetime.now(UTC)
        db.execute(
            "INSERT INTO agent_runs("
            "id,tenant_id,user_id,agent_id,project_id,question,status,answer,created_at,updated_at"
            ") VALUES(?,?,?,?,?,'无快照运行','completed','',?,?)",
            (str(uuid.uuid4()), tenant_id, user_id, agent_id, project_id, now, now),
        )
        db.commit()
    finally:
        db.close()

    with TestClient(app) as client:
        payload = client.get(
            f"/api/skills/effectiveness?days=30&project_id={project_id}",
            headers=_headers(account),
        ).json()
        assert payload["attribution"]["mode"] == "observational"
        assert payload["attribution"]["causal_claim"] is False
        assert payload["attribution"]["exposure_is_not_usage"] is True
        assert payload["baseline"]["runs"] == 6
        assert payload["baseline"]["completed_rate"] == 0.5
        assert payload["uncounted"]["runs_without_snapshot"] == 1

        listed = {item["skill_id"]: item for item in payload["skills"]}
        strong = listed[skill["id"]]
        assert strong["exposures"] == 7
        assert strong["terminal_runs"] == 6
        assert strong["completed"] == 4
        assert strong["completed_rate"] == 0.6667
        assert strong["sufficient_sample"] is True
        assert strong["avg_tokens"] == 100
        assert strong["tool_errors"] == 2
        assert strong["tool_error_rate"] == 0.3333
        assert strong["deltas_vs_baseline"]["completed_rate"] == 0.1667
        assert strong["deltas_vs_baseline"]["avg_tokens"] == -100
        assert "effectiveness_score" not in strong

        rare = listed[weak["id"]]
        assert rare["terminal_runs"] == 2
        assert rare["completed_rate"] is None
        assert rare["sufficient_sample"] is False
        assert rare["deltas_vs_baseline"]["completed_rate"] is None

        runs = client.get(
            f"/api/skills/effectiveness/runs?days=30&skill_id={skill['id']}",
            headers=_headers(account),
        ).json()
        assert len(runs) == 7
        assert all(item["skills"][0]["version"] == 1 for item in runs)
        assert all(item["tokens"] == 100 for item in runs)
        assert sum(1 for item in runs if item["tool_errors"]) == 2

        other = register_account("Skill Effectiveness Other")
        empty = client.get(
            "/api/skills/effectiveness?days=30", headers=_headers(other),
        ).json()
        assert empty["skills"] == []
        assert empty["uncounted"]["runs"] == 0


def test_effectiveness_filters_by_project_and_agent():
    from fastapi.testclient import TestClient

    from conftest import register_account
    from services.api.main import app

    account = register_account("Skill Effectiveness Filters")
    tenant_id, user_id = account["user"]["tenant_id"], account["user"]["id"]
    db = database.connect(tenant_id)
    try:
        project_a = _project(db, tenant_id, user_id, "A")
        project_b = _project(db, tenant_id, user_id, "B")
        agent_id = db.execute(
            "SELECT id FROM agent_definitions WHERE tenant_id=? ORDER BY name LIMIT 1",
            (tenant_id,),
        ).fetchone()["id"]
        skill = {
            "id": "33333333-3333-3333-3333-333333333333",
            "name": "scoped", "version": 2, "content_digest": "c" * 16,
        }
        _run(
            db, tenant_id, user_id, agent_id, status="completed", skill=skill,
            project_id=project_a,
        )
    finally:
        db.close()

    with TestClient(app) as client:
        inside = client.get(
            f"/api/skills/effectiveness?project_id={project_a}", headers=_headers(account),
        ).json()
        outside = client.get(
            f"/api/skills/effectiveness?project_id={project_b}", headers=_headers(account),
        ).json()
    assert inside["skills"][0]["skill_id"] == skill["id"]
    assert outside["skills"] == []
