"""IPX Team 协作 API：任务图、评审回环、租户隔离与并发保护。"""
from __future__ import annotations

import uuid


def _headers(account: dict) -> dict:
    return {"Authorization": f"Bearer {account['access_token']}"}


def _body(**overrides) -> dict:
    body = {
        "objective": "评估新供应商并生成报告",
        "tasks": [
            {"id": "collect", "title": "收集资料", "requires": ["research"]},
            {"id": "analyze", "title": "财务分析", "requires": ["finance"], "depends_on": ["collect"]},
            {"id": "report", "title": "生成报告", "requires": ["writing"], "depends_on": ["analyze"]},
        ],
        "agents": [
            {"id": "a-research", "capabilities": ["research"]},
            {"id": "a-finance", "capabilities": ["finance"]},
            {"id": "a-writer", "capabilities": ["writing"]},
        ],
    }
    body.update(overrides)
    return body


def test_collaboration_runs_the_full_review_loop():
    from fastapi.testclient import TestClient

    from conftest import register_account
    from services.api.main import app

    account = register_account("Team Tenant")
    headers = _headers(account)

    with TestClient(app) as client:
        created = client.post("/api/collaborations", headers=headers, json=_body())
        assert created.status_code == 201, created.text
        run = created.json()
        assert run["status"] == "RUNNING"
        assert run["ready_tasks"] == ["collect"]
        assert run["terminal"] is False
        assert run["tasks"]["collect"]["assignee"] == "a-research"
        run_id = run["run_id"]

        blocked = client.post(f"/api/collaborations/{run_id}/tasks/analyze/start", headers=headers)
        assert blocked.status_code == 400
        assert "blocked by unfinished dependencies" in blocked.json()["detail"]

        assert client.post(f"/api/collaborations/{run_id}/tasks/collect/start",
                           headers=headers).status_code == 200
        completed = client.post(f"/api/collaborations/{run_id}/tasks/collect/complete",
                                headers=headers, json={"result": {"documents": 12}})
        assert completed.status_code == 200
        assert completed.json()["ready_tasks"] == ["analyze"]
        assert completed.json()["version"] == 2

        for task_id in ("analyze", "report"):
            assert client.post(f"/api/collaborations/{run_id}/tasks/{task_id}/start",
                               headers=headers).status_code == 200
            done = client.post(f"/api/collaborations/{run_id}/tasks/{task_id}/complete",
                               headers=headers, json={"result": {"ok": True}})
            assert done.status_code == 200

        assert done.json()["status"] == "REVIEWING"
        revised = client.post(f"/api/collaborations/{run_id}/review", headers=headers,
                              json={"verdict": "REVISE", "feedback": "缺少违约条款"})
        assert revised.status_code == 200
        assert revised.json()["status"] == "REVISING"
        assert revised.json()["revision"] == 1
        assert {task["status"] for task in revised.json()["tasks"].values()} == {"PENDING"}

        accepted = client.post(f"/api/collaborations/{run_id}/review", headers=headers,
                               json={"verdict": "ACCEPT"})
        assert accepted.status_code == 200
        assert accepted.json()["status"] == "ACCEPTED"
        assert accepted.json()["terminal"] is True

        fetched = client.get(f"/api/collaborations/{run_id}", headers=headers)
        assert fetched.status_code == 200
        assert fetched.json()["status"] == "ACCEPTED"


def test_collaborations_are_tenant_scoped():
    from fastapi.testclient import TestClient

    from conftest import register_account
    from services.api.main import app

    first = register_account("First Team Tenant")
    second = register_account("Second Team Tenant")

    with TestClient(app) as client:
        created = client.post("/api/collaborations", headers=_headers(first), json=_body())
        assert created.status_code == 201
        run_id = created.json()["run_id"]

        assert client.get(f"/api/collaborations/{run_id}", headers=_headers(second)).status_code == 404
        assert _list_runs(client, second) == []
        assert [item["id"] for item in _list_runs(client, first)] == [run_id]


def _list_runs(client, account: dict) -> list[dict]:
    response = client.get("/api/collaborations", headers=_headers(account))
    assert response.status_code == 200
    return response.json()["runs"]


def test_invalid_graphs_and_missing_capabilities_are_rejected():
    from fastapi.testclient import TestClient

    from conftest import register_account
    from services.api.main import app

    account = register_account("Graph Tenant")
    headers = _headers(account)

    with TestClient(app) as client:
        cyclic = client.post("/api/collaborations", headers=headers, json=_body(tasks=[
            {"id": "a", "title": "A", "depends_on": ["b"]},
            {"id": "b", "title": "B", "depends_on": ["a"]},
        ]))
        assert cyclic.status_code == 422
        assert "cycle" in cyclic.json()["detail"]

        incapable = client.post("/api/collaborations", headers=headers, json=_body(
            agents=[{"id": "a-research", "capabilities": ["research"]}],
        ))
        assert incapable.status_code == 409
        assert "no agent advertises them" in incapable.json()["detail"]


def test_unknown_task_and_run_are_404():
    from fastapi.testclient import TestClient

    from conftest import register_account
    from services.api.main import app

    account = register_account("Unknown Tenant")
    headers = _headers(account)

    with TestClient(app) as client:
        assert client.get(f"/api/collaborations/{uuid.uuid4()}", headers=headers).status_code == 404
        run_id = client.post("/api/collaborations", headers=headers, json=_body()).json()["run_id"]
        missing = client.post(f"/api/collaborations/{run_id}/tasks/ghost/start", headers=headers)
        assert missing.status_code == 404


def test_concurrent_writers_get_a_conflict_instead_of_overwriting():
    from services.api import collaboration_store, database
    from services.team import CollaborationRun, TaskGraph, TaskSpec

    from conftest import register_account

    account = register_account("Concurrent Tenant")
    tenant = account["user"]["tenant_id"]
    run = CollaborationRun(objective="并发生成报告", graph=TaskGraph([TaskSpec("a", "A")]), tenant_id=tenant)

    db = database.connect(tenant)
    try:
        collaboration_store.create_run(db, run)
        db.commit()

        first, version = collaboration_store.load_run(db, tenant, run.run_id)
        second, _ = collaboration_store.load_run(db, tenant, run.run_id)

        first.revision = 1
        assert collaboration_store.save_run(db, first, expected_version=version) == version + 1
        db.commit()

        second.revision = 2
        try:
            collaboration_store.save_run(db, second, expected_version=version)
        except collaboration_store.CollaborationConflict as error:
            assert "modified concurrently" in str(error)
        else:  # pragma: no cover - the stale write must never win
            raise AssertionError("a stale write overwrote a newer collaboration run")
    finally:
        db.close()


def test_run_state_round_trips_through_storage():
    from services.api import collaboration_store, database
    from services.team import AgentProfile, CollaborationRun, TaskGraph, TaskSpec

    from conftest import register_account

    account = register_account("Roundtrip Tenant")
    tenant = account["user"]["tenant_id"]
    run = CollaborationRun(objective="回放", graph=TaskGraph([TaskSpec("a", "A")]), tenant_id=tenant)
    run.assign([AgentProfile("agent-1", "Agent", frozenset())])
    run.shared.put("supplier", "entity:supplier-42")

    db = database.connect(tenant)
    try:
        collaboration_store.create_run(db, run)
        db.commit()
        loaded, version = collaboration_store.load_run(db, tenant, run.run_id)
    finally:
        db.close()

    assert loaded.objective == "回放"
    assert loaded.status.value == "RUNNING"
    assert loaded.tasks["a"].assignee == "agent-1"
    assert loaded.shared.snapshot() == {"supplier": "entity:supplier-42"}
    assert version == 0
