"""Run delivery attempts: immutable planning/build/verification evidence."""
from __future__ import annotations

from fastapi.testclient import TestClient

import conftest
from services.api import database
from services.api.main import app


def _make_run():
    account = conftest.register_account("Run Delivery Attempts")
    tenant = account["user"]["tenant_id"]
    db = database.connect(tenant)
    agent_id = conftest.seed_agent(db, tenant, account["user"]["id"])
    run_id = conftest.seed_root_run(db, tenant, account["user"]["id"], agent_id)
    return account, db, run_id


def _attempt(no: int, *, status: str, parent: str | None = None) -> dict:
    return {
        "attempt_no": no,
        "parent_attempt_id": parent,
        "status": status,
        "goal": "计数器加号两次后减号应显示 1",
        "summary": "首轮通过" if status == "passed" else "减号没有生效",
        "plan": {
            "checks": [
                {"id": "plus-two", "expected": "计数：2"},
                {"id": "minus-one", "expected": "计数：1"},
            ],
            "allowed_paths": ["index.html"],
            "stop_conditions": ["最多自动修复 2 轮"],
        },
        "build": {
            "version": "0.1.0+counter.1",
            "sha256": "a" * 64,
            "files": [{"path": "index.html", "sha256": "b" * 64}],
        },
        "changes": [{"path": "index.html", "sha256": "b" * 64, "added": 2, "removed": 1}],
        "checks": [
            {"id": "plus-two", "status": "passed", "expected": "计数：2", "actual": "计数：2"},
            {"id": "minus-one", "status": "failed" if status == "failed" else "passed",
             "expected": "计数：1", "actual": "计数：2", "evidence": "counter-report.json#step-11"},
        ],
        "unresolved": ["减号按钮无效"] if status == "failed" else [],
        "evidence": ["/tmp/counter-report.json", "browser_task:bt_1"],
    }


def test_delivery_attempts_preserve_failed_round_and_link_the_repair():
    account, db, run_id = _make_run()
    try:
        with TestClient(app) as client:
            headers = {"Authorization": f"Bearer {account['access_token']}"}
            first = client.post(
                f"/api/runs/{run_id}/deliveries", headers=headers, json=_attempt(1, status="failed")
            )
            assert first.status_code == 201, first.text
            failed = first.json()
            assert failed["attempt_no"] == 1
            assert failed["status"] == "failed"
            assert failed["run_id"] == run_id
            assert len(failed["digest"]) == 64
            assert failed["build"]["version"] == "0.1.0+counter.1"
            assert failed["checks"][1]["status"] == "failed"
            assert failed["unresolved"] == ["减号按钮无效"]

            second = client.post(
                f"/api/runs/{run_id}/deliveries",
                headers=headers,
                json=_attempt(2, status="passed", parent=failed["id"]),
            )
            assert second.status_code == 201, second.text
            passed = second.json()
            assert passed["parent_attempt_id"] == failed["id"]
            assert passed["digest"] != failed["digest"]
            assert passed["unresolved"] == []

            listed = client.get(f"/api/runs/{run_id}/deliveries", headers=headers)
            assert listed.status_code == 200, listed.text
            rows = listed.json()
            assert [row["attempt_no"] for row in rows] == [1, 2]
            # 失败轮次仍完整保留，不能被后来的通过结果覆盖。
            assert rows[0]["status"] == "failed"
            assert rows[0]["checks"][1]["actual"] == "计数：2"
            assert rows[0]["unresolved"] == ["减号按钮无效"]

            duplicate = client.post(
                f"/api/runs/{run_id}/deliveries", headers=headers, json=_attempt(2, status="passed")
            )
            assert duplicate.status_code == 409
    finally:
        db.close()


def test_delivery_attempt_validates_parent_and_attempt_number():
    account, db, run_id = _make_run()
    try:
        with TestClient(app) as client:
            headers = {"Authorization": f"Bearer {account['access_token']}"}
            bad_parent = client.post(
                f"/api/runs/{run_id}/deliveries",
                headers=headers,
                json=_attempt(1, status="failed", parent="00000000-0000-0000-0000-000000000000"),
            )
            assert bad_parent.status_code == 422
            bad_number = client.post(
                f"/api/runs/{run_id}/deliveries",
                headers=headers,
                json=_attempt(0, status="failed"),
            )
            assert bad_number.status_code == 422
            missing_run = client.get(
                "/api/runs/00000000-0000-0000-0000-000000000000/deliveries",
                headers=headers,
            )
            assert missing_run.status_code == 404
    finally:
        db.close()


def test_r10_delivery_operation_replays_committed_record_and_allows_a_new_round():
    account, db, run_id = _make_run()
    tenant = account["user"]["tenant_id"]
    try:
        with TestClient(app) as client:
            headers = {"Authorization": f"Bearer {account['access_token']}"}
            first_payload = _attempt(1, status="failed")
            first_payload["operation_id"] = "r10-delivery-op-1"
            first = client.post(
                f"/api/runs/{run_id}/deliveries", headers=headers, json=first_payload
            )
            assert first.status_code == 201, first.text
            committed = first.json()
            assert committed["operation_id"] == "r10-delivery-op-1"

            # The record is already committed while the caller lost the
            # response. Retrying the same operation in a fresh API client must
            # return that immutable record instead of inserting another row.
            retried = client.post(
                f"/api/runs/{run_id}/deliveries", headers=headers, json=first_payload
            )
            assert retried.status_code == 201, retried.text
            replayed = retried.json()
            assert replayed["id"] == committed["id"]
            assert replayed["attempt_no"] == 1
            assert replayed["operation_id"] == "r10-delivery-op-1"
            assert replayed["digest"] == committed["digest"]

            changed = dict(first_payload)
            changed["summary"] = "同一 operation_id 的内容不能改变"
            conflict = client.post(
                f"/api/runs/{run_id}/deliveries", headers=headers, json=changed
            )
            assert conflict.status_code == 409
            assert "different delivery attempt" in conflict.text

            # A new round has a new operation_id and remains independently
            # creatable, pointing at the prior failed attempt.
            next_payload = _attempt(2, status="passed", parent=committed["id"])
            next_payload["operation_id"] = "r10-delivery-op-2"
            second = client.post(
                f"/api/runs/{run_id}/deliveries", headers=headers, json=next_payload
            )
            assert second.status_code == 201, second.text
            assert second.json()["attempt_no"] == 2
            assert second.json()["operation_id"] == "r10-delivery-op-2"

        fresh = database.connect(tenant)
        try:
            rows = fresh.execute(
                "SELECT id,operation_id,attempt_no,digest FROM run_delivery_attempts "
                "WHERE tenant_id=? AND run_id=? ORDER BY attempt_no",
                (tenant, run_id),
            ).fetchall()
            assert [(row["attempt_no"], row["operation_id"]) for row in rows] == [
                (1, "r10-delivery-op-1"),
                (2, "r10-delivery-op-2"),
            ]
            assert str(rows[0]["id"]) == committed["id"]
            audit_count = fresh.execute(
                "SELECT COUNT(*) AS count FROM audit_logs "
                "WHERE tenant_id=? AND action='run.delivery.record' AND resource_id=?",
                (tenant, committed["id"]),
            ).fetchone()
            assert int(audit_count["count"]) == 1
        finally:
            fresh.close()
    finally:
        db.close()


def test_r10_retry_when_peer_commits_between_operation_and_attempt_lookup(monkeypatch):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Event

    account, db, run_id = _make_run()
    headers = {"Authorization": f"Bearer {account['access_token']}"}
    payload = dict(_attempt(1, status="passed"), operation_id="r10-peer")
    path = f"/api/runs/{run_id}/deliveries"
    paused, committed = Event(), Event()
    execute = type(db).execute

    def interleave(conn, sql, *args, **kwargs):
        cursor = execute(conn, sql, *args, **kwargs)
        if "FROM run_delivery_attempts" in sql and "operation_id=?" in sql and not paused.is_set():
            paused.set()
            assert committed.wait(10)
        return cursor

    monkeypatch.setattr(type(db), "execute", interleave)
    try:
        with TestClient(app) as client, ThreadPoolExecutor(max_workers=1) as pool:
            pending = pool.submit(client.post, path, headers=headers, json=payload)
            try:
                assert paused.wait(10)
                peer = client.post(path, headers=headers, json=payload)
                assert peer.status_code == 201, peer.text
            finally:
                committed.set()
            retry = pending.result(timeout=10)
            assert retry.status_code == 201, retry.text
            assert retry.json()["id"] == peer.json()["id"]
            assert retry.json()["digest"] == peer.json()["digest"]
            assert len(client.get(path, headers=headers).json()) == 1
            count = db.execute(
                "SELECT COUNT(*) AS n FROM audit_logs WHERE tenant_id=? "
                "AND action='run.delivery.record' AND resource_id=?",
                (account["user"]["tenant_id"], peer.json()["id"]),
            ).fetchone()
            assert count["n"] == 1
    finally:
        db.close()
