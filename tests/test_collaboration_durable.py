"""协作运行的持久化认领、租约恢复与 Worker 驱动。"""
from __future__ import annotations

import asyncio
import threading
import uuid

from conftest import register_account


def _seed_run(account: dict) -> str:
    from services.api import collaboration_store, database
    from services.team import AgentProfile, CollaborationRun, TaskGraph, TaskSpec

    tenant = account["user"]["tenant_id"]
    run = CollaborationRun(
        objective="持久化执行验证",
        graph=TaskGraph([
            TaskSpec("a", "整理资料"),
            TaskSpec("b", "汇总成文", depends_on=("a",)),
        ]),
        tenant_id=tenant,
    )
    run.assign([AgentProfile("agent-1", "Agent One", frozenset())])
    db = database.connect(tenant)
    try:
        collaboration_store.create_run(db, run)
        db.commit()
    finally:
        db.close()
    return run.run_id


def _start_and_enqueue(tenant: str, run_id: str, task_id: str = "a") -> None:
    from services.api import collaboration_executions as queue, collaboration_store, database

    db = database.connect(tenant)
    try:
        run, version = collaboration_store.load_run(db, tenant, run_id)
        run.start(task_id)
        collaboration_store.save_run(db, run, expected_version=version)
        queue.enqueue(db, tenant, run_id, task_id, run.tasks[task_id].attempts + 1)
        db.commit()
    finally:
        db.close()


def _load(tenant: str, run_id: str):
    from services.api import collaboration_store, database

    db = database.connect(tenant)
    try:
        run, _ = collaboration_store.load_run(db, tenant, run_id)
        return run
    finally:
        db.close()


def test_enqueue_is_idempotent_and_claim_is_exclusive():
    from services.api import collaboration_executions as queue, database

    account = register_account("Durable Claim Tenant")
    tenant = account["user"]["tenant_id"]
    run_id = _seed_run(account)

    db = database.connect(tenant)
    try:
        assert queue.enqueue(db, tenant, run_id, "a", 1) is not None
        assert queue.enqueue(db, tenant, run_id, "a", 1) is None
        db.commit()
    finally:
        db.close()

    barrier = threading.Barrier(2)
    results: list[dict | None] = []

    def claim(owner: str) -> None:
        db = database.connect(tenant)
        try:
            barrier.wait(timeout=5)
            row = queue.claim_next(db, tenant, owner=owner, lease_seconds=60)
            db.commit()
            results.append(row)
        finally:
            db.close()

    threads = [threading.Thread(target=claim, args=(f"worker-{index}",)) for index in range(2)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()

    assert len([row for row in results if row]) == 1


def test_expire_without_child_run_requeues():
    from services.api import collaboration_executions as queue, database

    account = register_account("Durable Requeue Tenant")
    tenant = account["user"]["tenant_id"]
    run_id = _seed_run(account)
    db = database.connect(tenant)
    try:
        queue.enqueue(db, tenant, run_id, "a", 1)
        row = queue.claim_next(db, tenant, owner="worker-1", lease_seconds=60)
        assert row is not None
        db.execute(
            "UPDATE collaboration_task_executions "
            "SET lease_expires_at=now() - interval '1 second' WHERE id=?",
            (row["id"],),
        )
        db.commit()

        assert queue.expire_stale(db, tenant) == []
        db.commit()
        recovered = db.execute(
            "SELECT status FROM collaboration_task_executions WHERE id=?", (row["id"],),
        ).fetchone()
        assert recovered["status"] == "QUEUED"
    finally:
        db.close()


def test_expire_with_child_run_marks_uncertain_and_keeps_task():
    from services.api import collaboration_executions as queue, database

    account = register_account("Durable Uncertain Tenant")
    tenant = account["user"]["tenant_id"]
    run_id = _seed_run(account)
    _start_and_enqueue(tenant, run_id, "a")

    db = database.connect(tenant)
    try:
        row = queue.claim_next(db, tenant, owner="worker-1", lease_seconds=60)
        assert row is not None
        child_run_id = str(uuid.uuid4())
        assert queue.mark_running(db, row["id"], owner="worker-1",
                                  generation=row["lease_generation"], child_run_id=child_run_id)
        db.execute(
            "UPDATE collaboration_task_executions "
            "SET lease_expires_at=now() - interval '1 second' WHERE id=?",
            (row["id"],),
        )
        db.commit()
    finally:
        db.close()

    from services.team.dispatch_worker import recover

    assert recover(tenant) == 1
    run = _load(tenant, run_id)
    # 已有子运行：不自动重跑，也不直接判失败，等待人工对账。
    assert run.tasks["a"].status == "RUNNING"
    assert run.status.value == "RUNNING"

    db = database.connect(tenant)
    try:
        execution = queue.get(db, row["id"], tenant)
        assert execution["status"] == "UNCERTAIN"
    finally:
        db.close()


def test_dispatch_once_completes_dependency_chain():
    from services.team.dispatch_worker import dispatch_once

    account = register_account("Durable Chain Tenant")
    tenant = account["user"]["tenant_id"]
    run_id = _seed_run(account)
    _start_and_enqueue(tenant, run_id, "a")

    calls: list[tuple[str, str]] = []

    async def runner(agent_id: str, question: str, child_run_id: str | None) -> dict:
        if child_run_id is None:
            return {"run_id": str(uuid.uuid4()), "status": "queued"}
        calls.append((child_run_id, question))
        return {"run_id": child_run_id, "status": "completed", "answer": "done"}

    for _ in range(6):
        if not asyncio.run(dispatch_once("test-worker", runner, tenant_id=tenant)):
            break

    run = _load(tenant, run_id)
    assert [task.status for task in run.tasks.values()] == ["SUCCEEDED", "SUCCEEDED"], [
        (task.status, task.error) for task in run.tasks.values()
    ]
    assert run.status.value == "REVIEWING"
    assert len(calls) == 2
    assert "整理资料" in calls[0][1]
    assert "汇总成文" in calls[1][1]


def test_start_execute_enqueues_durable_execution():
    from fastapi.testclient import TestClient

    from services.api.main import app

    account = register_account("Durable API Tenant")
    headers = {"Authorization": f"Bearer {account['access_token']}"}
    body = {
        "objective": "入队验证",
        "tasks": [
            {"id": "a", "title": "整理资料"},
            {"id": "b", "title": "汇总成文", "depends_on": ["a"]},
        ],
        "agents": [{"id": "agent-1", "name": "Agent One"}],
    }
    with TestClient(app) as client:
        run = client.post("/api/collaborations", headers=headers, json=body).json()
        response = client.post(
            f"/api/collaborations/{run['run_id']}/tasks/a/start?execute=true",
            headers=headers,
        )
        assert response.status_code == 200, response.text
        payload = response.json()
        assert payload["executing"] is True
        assert payload["tasks"]["a"]["status"] == "RUNNING"
        assert payload["executions"][0]["status"] == "QUEUED"
        assert payload["executions"][0]["attempt"] == 1
