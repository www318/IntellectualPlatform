"""IPX AI Change Review：多 Agent 审查闭环验收。

用假模型验证：4 个专业 Agent 真的被调用、Finding 带文件/行号/Diff 证据、
证据验证拒绝伪造位置、成本按 Agent 归因、反馈与 SSE 时间线可用。
"""
from __future__ import annotations

import json

from conftest import register_account
from services.model_gateway.client import ChatResult

FILES = [
    {
        "path": "services/auth.py",
        "status": "modified",
        "additions": 2,
        "deletions": 0,
        "diff": "--- a/services/auth.py\n+++ b/services/auth.py\n+user = repository.get(resource_id)\n+return user\n",
    },
    {
        "path": "tests/test_auth.py",
        "status": "modified",
        "additions": 1,
        "deletions": 0,
        "diff": "--- a/tests/test_auth.py\n+++ b/tests/test_auth.py\n+def test_denied():\n",
    },
    {
        "path": "web/src/api.ts",
        "status": "modified",
        "additions": 1,
        "deletions": 0,
        "diff": "--- a/web/src/api.ts\n+++ b/web/src/api.ts\n+export const token = 'abc';\n",
    },
    {
        "path": "migrations/V001.sql",
        "status": "modified",
        "additions": 1,
        "deletions": 0,
        "diff": "--- a/migrations/V001.sql\n+++ b/migrations/V001.sql\n+CREATE TABLE demo(id uuid);\n",
    },
]


def _finding(category, severity, title, path, line, quote, confidence=0.9):
    return {
        "category": category,
        "severity": severity,
        "title": title,
        "description": title,
        "file_path": path,
        "start_line": line,
        "end_line": line,
        "quote": quote,
        "confidence": confidence,
        "reasoning": "根据本次 Diff 判断",
        "recommendation": "请人工复核",
    }


class _ReviewClient:
    model = "fake-review-model"

    def __init__(self):
        self.roles = []

    def complete(self, messages, *, temperature=None, max_tokens=None):
        system = messages[0]["content"]
        role = next(
            (
                role
                for role, label in (
                    ("code", "Code Review Agent"),
                    ("security", "Security Review Agent"),
                    ("test", "Test Review Agent"),
                    ("architecture", "Architecture Review Agent"),
                    ("reviewer", "Reviewer Agent"),
                )
                if label in system
            ),
            "unknown",
        )
        self.roles.append(role)
        if role == "code":
            item = _finding(
                "BUG", "HIGH", "缺少空值判断", "services/auth.py", 1,
                "user = repository.get(resource_id)",
            )
            findings = [item, dict(item)]
        elif role == "security":
            findings = [
                _finding(
                    "SECURITY", "HIGH", "缺少租户归属校验", "services/auth.py", 1,
                    "user = repository.get(resource_id)", 0.6,
                ),
                _finding(
                    "SECURITY", "CRITICAL", "伪造的行号", "services/auth.py", 9999,
                    "not in diff", 0.99,
                ),
            ]
        elif role == "test":
            findings = [
                {
                    "category": "TEST_COVERAGE",
                    "severity": "MEDIUM",
                    "title": "缺少拒绝路径测试",
                    "description": "未覆盖权限拒绝场景",
                    "file_path": "services/auth.py",
                    "start_line": 0,
                    "quote": "",
                    "confidence": 0.7,
                }
            ]
        elif role == "architecture":
            findings = [
                _finding(
                    "ARCHITECTURE", "LOW", "Router 直接访问仓储", "web/src/api.ts", 1,
                    "export const token = 'abc';",
                )
            ]
        else:
            findings = []
        text = json.dumps(
            {"findings": findings, "summary": f"{role} 完成"}, ensure_ascii=False
        )
        return ChatResult(
            text=text, model=self.model, prompt_tokens=20, completion_tokens=10, latency_ms=3
        )


class _Account:
    pass


def _headers(account):
    return {"Authorization": f"Bearer {account['access_token']}"}


def _create_digest(client, headers):
    return client.post(
        "/api/change-reviews/digests",
        headers=headers,
        json={
            "branch": "feat/multi-agent",
            "signature": "sig-multi",
            "stats": {"total": len(FILES), "included": len(FILES)},
            "files": FILES,
            "batches": [{"index": 1, "files": FILES}],
        },
    ).json()["id"]


def test_multi_agent_review_closed_loop(monkeypatch, db_rows):
    from fastapi.testclient import TestClient
    from services.api import routers
    from services.api.main import app

    fake = _ReviewClient()
    monkeypatch.setattr(routers.change_review_sessions, "get_chat_client", lambda: fake)

    with TestClient(app) as client:
        account = register_account(
            tenant_name="Review Tenant",
            name="Review User",
            email="multi-review@example.test",
        )
        headers = _headers(account)
        digest_id = _create_digest(client, headers)
        created = client.post(
            "/api/change-reviews/sessions",
            headers=headers,
            json={"digest_id": digest_id, "strategy": "full", "options": {"max_parallel_agents": 4}},
        )
        assert created.status_code == 200, created.text
        body = created.json()
        assert body["status"] == "completed"
        session_id = body["review_id"]
        assert set(fake.roles) == {"code", "security", "test", "architecture", "reviewer"}

        agents = client.get(
            f"/api/change-reviews/sessions/{session_id}/agents", headers=headers
        ).json()
        assert len(agents) == 4
        assert all(agent["status"] == "succeeded" for agent in agents)
        assert len([agent["costUsd"] for agent in agents]) == 4

        findings = client.get(
            f"/api/change-reviews/sessions/{session_id}/findings", headers=headers
        ).json()
        assert len(findings) == 6
        invalid = [item for item in findings if item["verificationStatus"] == "EVIDENCE_INVALID"]
        assert len(invalid) == 1
        assert invalid[0]["startLine"] == 9999
        assert any(item["sourceAgentRole"] == "test" for item in findings)
        canonical = {item["canonicalFindingId"] for item in findings if item["canonicalFindingId"]}
        assert len(canonical) < len(findings)

        report = client.get(
            f"/api/change-reviews/sessions/{session_id}/report", headers=headers
        ).json()
        assert report["findingCount"] == 5
        assert report["totalFiles"] == 4
        assert len(report["agents"]) == 4
        assert report["rootRunId"]

        costs = client.get(
            f"/api/change-reviews/sessions/{session_id}/costs", headers=headers
        ).json()
        assert costs["totalUsd"] >= 0
        assert len(costs["agents"]) == 4

        usage = db_rows.execute(
            "SELECT purpose, run_id FROM model_usage WHERE tenant_id=? AND purpose='change_review'",
            (account["user"]["tenant_id"],),
        ).fetchall()
        assert len(usage) == 5
        assert all(row["run_id"] for row in usage)

        # E2E-06-01a：审查终态写一条经验事件（证据层可见，不含原始 Prompt/Diff）。
        from fixtures.change_review import tenant_db

        event_db = tenant_db(account["user"]["tenant_id"])
        try:
            rows = event_db.execute(
                "SELECT payload FROM outbox_events WHERE tenant_id=? AND event_type=?",
                (account["user"]["tenant_id"], "ipx.experience.event.v1"),
            ).fetchall()
        finally:
            event_db.close()
        assert len(rows) == 1
        envelope = rows[0]["payload"]
        if isinstance(envelope, str):
            envelope = json.loads(envelope)
        assert envelope["event"] == "review.completed"
        assert envelope["session_id"] == session_id
        assert envelope["summary"]["status"] == "completed"
        assert envelope["summary"]["findings"] == 5

        with client.stream(
            "GET",
            f"/api/change-reviews/sessions/{session_id}/events?after=0&timeout=1",
            headers=headers,
        ) as response:
            assert response.status_code == 200
            events = "".join(response.iter_text())
        assert "execution.run.succeeded" in events
        assert "execution.team.task.started" in events

        finding_id = findings[0]["id"]
        feedback = client.post(
            f"/api/change-reviews/sessions/{session_id}/findings/{finding_id}/feedback",
            headers=headers,
            json={"decision": "accepted", "note": "确认"},
        )
        assert feedback.status_code == 200
        updated = client.get(
            f"/api/change-reviews/sessions/{session_id}/findings", headers=headers
        ).json()
        assert next(item for item in updated if item["id"] == finding_id)["verificationStatus"] == "CONFIRMED"

        other = register_account(
            tenant_name="Other Tenant",
            name="Other User",
            email="other-review@example.test",
        )
        assert client.get(
            f"/api/change-reviews/sessions/{session_id}", headers=_headers(other)
        ).status_code == 404


def test_agent_failure_does_not_lose_other_results(monkeypatch):
    from fastapi.testclient import TestClient
    from services.api import routers
    from services.api.main import app

    class _FlakyClient(_ReviewClient):
        def complete(self, messages, *, temperature=None, max_tokens=None):
            if "Security Review Agent" in messages[0]["content"]:
                raise TimeoutError("security agent timed out")
            return super().complete(messages, temperature=temperature, max_tokens=max_tokens)

    monkeypatch.setattr(routers.change_review_sessions, "get_chat_client", lambda: _FlakyClient())

    with TestClient(app) as client:
        headers = _headers(
            register_account(
                tenant_name="Flaky Tenant",
                name="Flaky User",
                email="flaky-review@example.test",
            )
        )
        digest_id = _create_digest(client, headers)
        created = client.post(
            "/api/change-reviews/sessions",
            headers=headers,
            json={"digest_id": digest_id, "options": {}},
        )
        assert created.status_code == 200
        assert created.json()["status"] == "partially_completed"
        agents = client.get(
            f"/api/change-reviews/sessions/{created.json()['review_id']}/agents",
            headers=headers,
        ).json()
        failed = next(agent for agent in agents if agent["role"] == "security")
        assert failed["status"] == "failed"
        assert "timed out" in failed["error"]
        assert any(agent["status"] == "succeeded" for agent in agents)


def test_planner_skips_unmatched_roles():
    from services.change_review.planner import plan_tasks

    digest = {"files": [{"path": "README.md", "diff": "+docs"}]}
    tasks, skipped = plan_tasks(digest)
    assert tasks == []
    assert {item.role for item in skipped} == {"code", "security", "test", "architecture"}
    assert all(item.reason for item in skipped)


def test_evidence_validator_rejects_fabricated_location():
    from services.change_review.evidence import validate_finding
    from services.change_review.schemas import Finding

    digest = {"files": FILES}
    valid = Finding(
        category="SECURITY", severity="HIGH", title="t",
        file_path="services/auth.py", start_line=1,
        quote="user = repository.get(resource_id)",
    )
    assert validate_finding(valid, digest) == "EVIDENCE_VALID"
    assert validate_finding(valid.model_copy(update={"start_line": 9999}), digest) == "EVIDENCE_INVALID"
    assert validate_finding(valid.model_copy(update={"quote": "not in diff"}), digest) == "EVIDENCE_INVALID"
    assert validate_finding(valid.model_copy(update={"file_path": "missing.py"}), digest) == "EVIDENCE_INVALID"


def test_deduplicate_keeps_strongest_and_merges_sources():
    from services.change_review.deduplicator import deduplicate
    from services.change_review.schemas import Finding

    first = Finding(
        category="BUG", severity="MEDIUM", title="缺少空值判断",
        description="原始描述", file_path="a.py", start_line=2, confidence=0.6,
    )
    second = first.model_copy(update={"severity": "HIGH", "confidence": 0.9})
    merged = deduplicate([first, second])
    assert len(merged) == 1
    assert merged[0].severity == "HIGH"
    assert merged[0].confidence == 0.9
