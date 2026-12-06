"""Skill Candidate 多来源映射（E2E-06-05-03）。"""
from __future__ import annotations

import json
import uuid
from datetime import UTC, datetime, timedelta

from services.api import database


def _headers(account: dict) -> dict:
    return {"Authorization": f"Bearer {account['access_token']}"}


def _project(db, tenant_id: str, user_id: str, name: str = "IPX") -> str:
    project_id = str(uuid.uuid4())
    db.execute(
        "INSERT INTO projects(id,tenant_id,name,slug,created_by) VALUES(?,?,?,?,?)",
        (project_id, tenant_id, name, f"p-{uuid.uuid4().hex[:8]}", user_id),
    )
    db.commit()
    return project_id


def _completed_run(db, tenant_id: str, user_id: str, agent_id: str, project_id: str | None) -> str:
    run_id = str(uuid.uuid4())
    db.execute(
        "INSERT INTO agent_runs(id,tenant_id,user_id,agent_id,project_id,question,status,answer) "
        "VALUES(?,?,?,?,?,'受控交付流程', 'completed','done')",
        (run_id, tenant_id, user_id, agent_id, project_id),
    )
    db.execute(
        "INSERT INTO agent_run_steps(id,tenant_id,run_id,step_index,tool_name,status,arguments_json,result_json) "
        "VALUES(?,?,?,1,'shell','completed','{}','{}')",
        (str(uuid.uuid4()), tenant_id, run_id),
    )
    db.commit()
    return run_id


def test_candidate_accepts_multiple_run_sources_idempotently():
    from fastapi.testclient import TestClient

    from conftest import register_account
    from services.api.main import app

    account = register_account("Skill Source Tenant")
    tenant_id, user_id = account["user"]["tenant_id"], account["user"]["id"]
    db = database.connect(tenant_id)
    try:
        project_id = _project(db, tenant_id, user_id)
    finally:
        db.close()
    with TestClient(app) as client:
        agent_id = client.get("/api/agents", headers=_headers(account)).json()[0]["id"]
        db = database.connect(tenant_id)
        try:
            first = _completed_run(db, tenant_id, user_id, agent_id, project_id)
            second = _completed_run(db, tenant_id, user_id, agent_id, project_id)
        finally:
            db.close()

        candidate = client.post(
            "/api/learning/candidates", headers=_headers(account), json={"run_id": first},
        ).json()["candidate"]
        assert candidate["project_id"] == project_id

        added = client.post(
            f"/api/learning/candidates/{candidate['id']}/sources",
            headers=_headers(account),
            json={"source_type": "run", "source_id": second, "contribution": "second run"},
        )
        assert added.status_code == 201, added.text
        assert added.json()["created"] is True

        duplicate = client.post(
            f"/api/learning/candidates/{candidate['id']}/sources",
            headers=_headers(account),
            json={"source_type": "run", "source_id": second},
        )
        assert duplicate.status_code == 201
        assert duplicate.json()["created"] is False

        listed = client.get(
            f"/api/learning/candidates/{candidate['id']}/sources", headers=_headers(account),
        ).json()
        assert {(item["source_type"], item["source_id"]) for item in listed} == {
            ("run", first), ("run", second),
        }


def _chain_events(
    db, tenant_id: str, project_id: str, session_id: str, *, started: datetime | None = None,
) -> None:
    """一条真实的 apply→commit→ci→merge 证据链。"""
    events = [
        ("delivery.applied", {"files": 2, "applied": 2, "failed": 0}),
        ("delivery.committed", {"file_count": 2, "parent_matches_expected": True}),
        ("delivery.ci_verified", {"checks": 2, "failed": 0}),
        ("delivery.merged", {"target_branch": "main", "source_branch": "ipx/e2e"}),
    ]
    began = started or datetime.now(UTC)
    for index, (event, summary) in enumerate(events):
        db.execute(
            "INSERT INTO experience_events("
            "id,tenant_id,source_type,source_id,event,dedupe_key,project_id,session_id,payload,occurred_at"
            ") VALUES(?,?,?,?,?,?,?,?,?,?)",
            (
                str(uuid.uuid4()), tenant_id, "delivery_apply", str(uuid.uuid4()), event,
                f"delivery:{session_id}:{event}", project_id, session_id,
                {"summary": summary}, began + timedelta(seconds=index),
            ),
        )
    db.commit()


def test_extraction_needs_repeated_success_and_keeps_sources():
    from fastapi.testclient import TestClient

    from conftest import register_account
    from services.api.main import app

    account = register_account("Skill Extraction Tenant")
    tenant_id, user_id = account["user"]["tenant_id"], account["user"]["id"]
    db = database.connect(tenant_id)
    try:
        project_id = _project(db, tenant_id, user_id)
        first_session = str(uuid.uuid4())
        _chain_events(db, tenant_id, project_id, first_session)
    finally:
        db.close()

    with TestClient(app) as client:
        first = client.post(
            "/api/learning/candidates/extract", headers=_headers(account),
            json={"project_id": project_id},
        )
        assert first.status_code == 200, first.text
        assert first.json()["created"] == 1

        candidates = client.get(
            f"/api/learning/candidates?project_id={project_id}", headers=_headers(account),
        ).json()
        assert len(candidates) == 1
        candidate = candidates[0]
        assert candidate["confidence"] == 0.5
        assert candidate["status"] == "pending"
        assert candidate["scope"] == "project"
        assert len(candidate["steps"]) == 7

        # 单次成功不能通过评估，因此不能发布。
        evaluated = client.post(
            f"/api/learning/candidates/{candidate['id']}/evaluate", headers=_headers(account),
        ).json()
        assert evaluated["status"] == "pending"
        assert evaluated["evaluation"]["evidence_ok"] is False

        db = database.connect(tenant_id)
        try:
            second_session = str(uuid.uuid4())
            _chain_events(db, tenant_id, project_id, second_session, started=datetime.now(UTC) + timedelta(minutes=1))
        finally:
            db.close()
        second = client.post(
            "/api/learning/candidates/extract", headers=_headers(account),
            json={"project_id": project_id},
        ).json()
        assert second["created"] == 0
        assert second["sources_added"] == 1

        updated = client.get(
            f"/api/learning/candidates/{candidate['id']}", headers=_headers(account),
        ).json()
        assert updated["confidence"] == 0.85
        evaluated = client.post(
            f"/api/learning/candidates/{candidate['id']}/evaluate", headers=_headers(account),
        ).json()
        assert evaluated["status"] == "evaluated"

        duplicate = client.post(
            "/api/learning/candidates/extract", headers=_headers(account),
            json={"project_id": project_id},
        ).json()
        assert duplicate["sources_added"] == 0
        sources = client.get(
            f"/api/learning/candidates/{candidate['id']}/sources", headers=_headers(account),
        ).json()
        assert {item["source_id"] for item in sources} == {first_session, second_session}


def test_failure_recovery_only_contributes_failure_handling():
    from fastapi.testclient import TestClient

    from conftest import register_account
    from services.api.main import app

    account = register_account("Skill Failure Tenant")
    tenant_id, user_id = account["user"]["tenant_id"], account["user"]["id"]
    db = database.connect(tenant_id)
    try:
        project_id = _project(db, tenant_id, user_id)
        failed_session = str(uuid.uuid4())
        db.execute(
            "INSERT INTO experience_events("
            "id,tenant_id,source_type,source_id,event,dedupe_key,project_id,session_id,payload"
            ") VALUES(?,?,?,?,?,?,?,?,?)",
            (
                str(uuid.uuid4()), tenant_id, "delivery_apply", str(uuid.uuid4()),
                "delivery.apply_failed", f"delivery:{failed_session}:failed", project_id,
                failed_session, {"summary": {"files": 2, "failed": 2}},
            ),
        )
        db.commit()
    finally:
        db.close()

    with TestClient(app) as client:
        result = client.post(
            "/api/learning/candidates/extract", headers=_headers(account),
            json={"project_id": project_id},
        ).json()
        assert result["created"] == 0
        assert client.get(
            f"/api/learning/candidates?project_id={project_id}", headers=_headers(account),
        ).json() == []


def test_request_changes_is_terminal_and_blocks_publish():
    from fastapi.testclient import TestClient

    from conftest import register_account
    from services.api.main import app

    account = register_account("Skill Governance Tenant")
    tenant_id, user_id = account["user"]["tenant_id"], account["user"]["id"]
    db = database.connect(tenant_id)
    try:
        project_id = _project(db, tenant_id, user_id)
    finally:
        db.close()
    with TestClient(app) as client:
        agent_id = client.get("/api/agents", headers=_headers(account)).json()[0]["id"]
        db = database.connect(tenant_id)
        try:
            run_id = _completed_run(db, tenant_id, user_id, agent_id, project_id)
        finally:
            db.close()
        candidate = client.post(
            "/api/learning/candidates", headers=_headers(account), json={"run_id": run_id},
        ).json()["candidate"]
        assert candidate["status"] == "evaluated"

        changed = client.post(
            f"/api/learning/candidates/{candidate['id']}/decision",
            headers=_headers(account),
            json={"decision": "request_changes", "reason": "补充失败处理"},
        )
        assert changed.status_code == 200, changed.text
        assert changed.json()["status"] == "changes_requested"

        blocked = client.post(
            f"/api/learning/candidates/{candidate['id']}/decision",
            headers=_headers(account),
            json={"decision": "publish"},
        )
        assert blocked.status_code == 409


def test_cross_tenant_and_cross_project_sources_are_rejected():
    from fastapi.testclient import TestClient

    from conftest import register_account
    from services.api.main import app

    first = register_account("Source Tenant A")
    second = register_account("Source Tenant B")
    tenant_id, user_id = first["user"]["tenant_id"], first["user"]["id"]
    other_tenant, other_user = second["user"]["tenant_id"], second["user"]["id"]

    db = database.connect(tenant_id)
    try:
        project_a = _project(db, tenant_id, user_id, "Project A")
        project_b = _project(db, tenant_id, user_id, "Project B")
    finally:
        db.close()
    db = database.connect(other_tenant)
    try:
        foreign_project = _project(db, other_tenant, other_user, "Foreign")
    finally:
        db.close()

    with TestClient(app) as client:
        agent_id = client.get("/api/agents", headers=_headers(first)).json()[0]["id"]
        other_agent = client.get("/api/agents", headers=_headers(second)).json()[0]["id"]
        db = database.connect(tenant_id)
        try:
            own_run = _completed_run(db, tenant_id, user_id, agent_id, project_a)
            other_project_run = _completed_run(db, tenant_id, user_id, agent_id, project_b)
        finally:
            db.close()
        db = database.connect(other_tenant)
        try:
            foreign_run = _completed_run(db, other_tenant, other_user, other_agent, foreign_project)
        finally:
            db.close()

        candidate = client.post(
            "/api/learning/candidates", headers=_headers(first), json={"run_id": own_run},
        ).json()["candidate"]

        cross_tenant = client.post(
            f"/api/learning/candidates/{candidate['id']}/sources",
            headers=_headers(first),
            json={"source_type": "run", "source_id": foreign_run},
        )
        assert cross_tenant.status_code == 404

        cross_project = client.post(
            f"/api/learning/candidates/{candidate['id']}/sources",
            headers=_headers(first),
            json={"source_type": "run", "source_id": other_project_run},
        )
        assert cross_project.status_code == 422
