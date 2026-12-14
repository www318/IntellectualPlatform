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
