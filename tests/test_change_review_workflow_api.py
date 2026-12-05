"""CR-13/14/16/17：审查发起、实时执行、冲突裁决与完整报告的 API 验收。

覆盖：
- 延迟执行会话 + Idempotency-Key（重复点击不产生第二个会话）；
- POST .../start 幂等（重复启动不产生第二个批次）;
- Analysis Batch 创建/执行幂等，PROPOSED 决策真正落库;
- 冲突人工裁决的乐观锁、重新打开规则与幂等重放;
- 完整审查报告的分区与未解决问题清单。
"""
from __future__ import annotations

import json
import re
import time

from fastapi.testclient import TestClient

from fixtures.change_review import new_tenant, scenario_conflict, tenant_db
from services.api import routers
from services.api.main import app
from services.change_review.reviewer.llm_models import REVIEWER_OUTPUT_SCHEMA_VERSION
from services.model_gateway.client import ChatResult
from testlib import issue_token

FILES = [
    {
        "path": "services/auth.py",
        "status": "modified",
        "additions": 2,
        "deletions": 0,
        "diff": (
            "--- a/services/auth.py\n+++ b/services/auth.py\n"
            "+user = repository.get(resource_id)\n+return user\n"
        ),
    }
]

_FINGERPRINT_RE = re.compile(r'context_fingerprint exactly as: "([0-9a-f]{64})"')
_MARKER_START = "<<<UNTRUSTED_REVIEW_DATA>>>"
_MARKER_END = "<<<END_UNTRUSTED_REVIEW_DATA>>>"


def _headers(account: dict) -> dict[str, str]:
    return {"Authorization": f"Bearer {account['access_token']}"}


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


class _AgentClient:
    """多 Agent 审查用的假模型：每个角色返回一条可定位的 Finding。"""

    model = "fake-agent-model"

    def __init__(self):
        self.calls = 0

    def complete(self, messages, *, temperature=None, max_tokens=None):
        self.calls += 1
        system = messages[0]["content"]
        if "Security Review Agent" in system:
            findings = [
                _finding(
                    "SECURITY", "HIGH", "缺少租户归属校验", "services/auth.py", 1,
                    "user = repository.get(resource_id)",
                )
            ]
        elif "Code Review Agent" in system:
            findings = [
                _finding(
                    "BUG", "MEDIUM", "缺少空值判断", "services/auth.py", 1,
                    "user = repository.get(resource_id)",
                )
            ]
        else:
            findings = []
        return ChatResult(
            text=json.dumps({"findings": findings, "summary": "done"}, ensure_ascii=False),
            model=self.model,
            prompt_tokens=10,
            completion_tokens=5,
            latency_ms=2,
        )


class _ReviewerClient:
    """Reviewer 假模型：从 Prompt 里回读指纹与 Finding，生成合法结构化输出。"""

    model = "fake-reviewer-model"
    provider = "fake"

    def __init__(self):
        self.calls = 0

    def complete(self, messages, *, temperature=None, max_tokens=None):
        self.calls += 1
        user = messages[1]["content"]
        fingerprint = _FINGERPRINT_RE.search(user).group(1)
        body = user.split(_MARKER_START, 1)[1].split(_MARKER_END, 1)[0]
        context = json.loads(body)
        decisions = []
        for finding in context["findings"]:
            evidence_ids = [
                item["evidenceId"] for item in finding.get("evidence") or [] if "evidenceId" in item
            ]
            decisions.append(
                {
                    "finding_id": finding["findingId"],
                    "verdict": "CONFIRMED",
                    "confidence": 0.8,
                    "rationale": "diff evidence supports the finding",
                    "evidence_ids": evidence_ids[:1],
                    "conflict_group_ids": list(finding.get("conflictGroupIds") or []),
                    "missing_evidence": [],
                }
            )
        payload = {
            "schema_version": REVIEWER_OUTPUT_SCHEMA_VERSION,
            "context_fingerprint": fingerprint,
            "overall_assessment": "confirmed",
            "decisions": decisions,
            "unresolved_questions": [],
            "summary": "ok",
        }
        return ChatResult(
            text=json.dumps(payload, ensure_ascii=False),
            model=self.model,
            prompt_tokens=30,
            completion_tokens=12,
            latency_ms=4,
        )


def _digest(client: TestClient, account: dict) -> str:
    return client.post(
        "/api/change-reviews/digests",
        headers=_headers(account),
        json={
            "branch": "feat/cr-workflow",
            "signature": "sig-cr-workflow",
            "stats": {"total": len(FILES), "included": len(FILES)},
            "files": FILES,
            "batches": [{"index": 1, "files": FILES}],
        },
    ).json()["id"]


def _wait_for_terminal(client: TestClient, account: dict, session_id: str, timeout: float = 20.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        row = client.get(
            f"/api/change-reviews/sessions/{session_id}", headers=_headers(account)
        ).json()
        if row["status"] not in ("prepared", "running", "pending"):
            return row
        time.sleep(0.2)
    raise AssertionError("审查会话未在超时时间内终结")


def test_deferred_session_start_is_idempotent(monkeypatch):
    agent_client = _AgentClient()
    monkeypatch.setattr(routers.change_review_sessions, "get_chat_client", lambda: agent_client)

    with TestClient(app) as client:
        account = new_tenant("CR Deferred")
        headers = _headers(account)
        digest_id = _digest(client, account)

        created = client.post(
            "/api/change-reviews/sessions",
            headers={**headers, "Idempotency-Key": "review-1"},
            json={"digest_id": digest_id, "deferExecution": True},
        )
        assert created.status_code == 200, created.text
        session_id = created.json()["review_id"]
        assert created.json()["status"] == "prepared"

        # 重复点击：同一个幂等键复用同一个会话，不产生第二个审查任务。
        again = client.post(
            "/api/change-reviews/sessions",
            headers={**headers, "Idempotency-Key": "review-1"},
            json={"digest_id": digest_id, "deferExecution": True},
        )
        assert again.json()["review_id"] == session_id
        assert again.json()["reused"] is True

        started = client.post(f"/api/change-reviews/sessions/{session_id}/start", headers=headers)
        assert started.status_code == 200, started.text
        assert started.json()["started"] is True

        # 重复启动：不会创建第二个批次，也不会再次调用模型。
        second = client.post(f"/api/change-reviews/sessions/{session_id}/start", headers=headers)
        assert second.json()["started"] is False
        assert second.json()["reused"] is True

        row = _wait_for_terminal(client, account, session_id)
        assert row["status"] in ("completed", "partially_completed")
        assert row["findingCount"] >= 1

        with client.stream(
            "GET",
            f"/api/change-reviews/sessions/{session_id}/events?after=0&timeout=1",
            headers=headers,
        ) as response:
            assert response.status_code == 200
            events = "".join(response.iter_text())
        assert "execution.run.started" in events
        assert "execution.team.task.started" in events


def test_analysis_batch_creates_decisions_and_is_idempotent(monkeypatch):
    agent_client = _AgentClient()
    reviewer_client = _ReviewerClient()

    def factory():
        # 多 Agent 阶段与 Reviewer 阶段共用一个工厂：按 Prompt 区分。
        return agent_client

    monkeypatch.setattr(routers.change_review_sessions, "get_chat_client", factory)

    with TestClient(app) as client:
        account = new_tenant("CR Batch")
        headers = _headers(account)
        digest_id = _digest(client, account)
        session_id = client.post(
            "/api/change-reviews/sessions",
            headers=headers,
            json={"digest_id": digest_id},
        ).json()["review_id"]

        batch = client.post(
            f"/api/change-reviews/sessions/{session_id}/decision-runs",
            headers=headers,
            json={},
        )
        assert batch.status_code == 200, batch.text
        run_id = batch.json()["decisionRunId"]
        assert batch.json()["created"] is True
        assert batch.json()["findings"] >= 1
        assert len(batch.json()["contextFingerprint"]) == 64

        # 同一冻结输入重复创建：复用同一个 Decision Run。
        repeat = client.post(
            f"/api/change-reviews/sessions/{session_id}/decision-runs",
            headers=headers,
            json={},
        )
        assert repeat.json()["decisionRunId"] == run_id
        assert repeat.json()["created"] is False

        monkeypatch.setattr(routers.change_review_sessions, "get_chat_client", lambda: reviewer_client)
        executed = client.post(
            f"/api/change-reviews/sessions/{session_id}/decision-runs/{run_id}/execute",
            headers=headers,
            json={},
        )
        assert executed.status_code == 200, executed.text
        assert executed.json()["status"] == "SUCCEEDED"
        assert len(executed.json()["decisions"]) == batch.json()["findings"]
        calls = reviewer_client.calls

        # E2E-05a：Reviewer 成功后立即自动验证，不改变 PROPOSED 原行。
        auto = executed.json()["autoValidation"]
        assert auto["status"] == "COMPLETED"
        assert auto["total"] >= 1
        assert auto["counts"]["VALIDATED"] >= 1
        assert sum(auto["counts"].values()) == auto["total"]

        replay = client.post(
            f"/api/change-reviews/sessions/{session_id}/decision-runs/{run_id}/execute",
            headers=headers,
            json={},
        )
        assert replay.json()["status"] == "SUCCEEDED"
        assert replay.json()["reused"] is True
        assert reviewer_client.calls == calls  # 幂等：不重复调模型

        runs = client.get(
            f"/api/change-reviews/sessions/{session_id}/decision-runs", headers=headers
        ).json()
        assert any(item["id"] == run_id and item["decisionCount"] > 0 for item in runs)

        decisions = client.get(
            f"/api/change-reviews/sessions/{session_id}/decision-runs/{run_id}/decisions",
            headers=headers,
        ).json()
        # 原 PROPOSED 行保留（追加语义），自动验证的终态另行追加一行。
        stages = [item["stage"] for item in decisions]
        assert stages.count("PROPOSED") == batch.json()["findings"]
        appended = len(stages) - stages.count("PROPOSED")
        assert appended == (
            auto["counts"]["VALIDATED"]
            + auto["counts"]["REJECTED"]
            + auto["counts"]["NEEDS_HUMAN"]
        )

        resolved = client.post(
            f"/api/change-reviews/sessions/{session_id}/decision-runs/{run_id}/conflict-resolutions",
            headers=headers,
        )
        assert resolved.status_code == 200, resolved.text
        assert "resolutions" in resolved.json()
        # 裁决后再次自动验证：没有待验证的 PROPOSED 决策时为 SKIPPED。
        assert resolved.json()["autoValidation"]["status"] in ("COMPLETED", "SKIPPED")

        report = client.get(
            f"/api/change-reviews/sessions/{session_id}/review-report", headers=headers
        ).json()
        assert set(report) >= {
            "session",
            "digest",
            "agents",
            "findings",
            "decisionRuns",
            "decisions",
            "evidence",
            "conflicts",
            "humanReview",
            "validations",
            "reviewerExecutions",
            "cost",
            "timeline",
            "unresolved",
        }
        assert report["digest"]["branch"] == "feat/cr-workflow"
        assert report["decisions"]
        assert report["cost"]["promptTokens"] > 0
        assert report["timeline"]
        assert "needsHumanDecisions" in report["unresolved"]


def test_conflict_arbitration_enforces_version_and_reopen():
    account = new_tenant("CR Arbitrate")
    tenant_id = account["user"]["tenant_id"]
    db = tenant_db(tenant_id)
    try:
        data = scenario_conflict(db, tenant_id)
    finally:
        db.close()

    with TestClient(app) as client:
        headers = _headers(account)
        session_id, group_id = data["session_id"], data["group_id"]
        detail = client.get(
            f"/api/change-reviews/sessions/{session_id}/conflicts/{group_id}", headers=headers
        ).json()
        assert detail["version"] == 1
        assert detail["arbitrations"] == []

        stale = client.post(
            f"/api/change-reviews/sessions/{session_id}/conflicts/{group_id}/arbitrations",
            headers=headers,
            json={
                "action": "KEEP_MEMBER",
                "rationale": "stale version",
                "expectedVersion": 99,
                "canonicalFindingId": data["high_finding"],
            },
        )
        assert stale.status_code == 409, stale.text
        assert stale.json()["detail"]["latest"]["version"] == 1

        first = client.post(
            f"/api/change-reviews/sessions/{session_id}/conflicts/{group_id}/arbitrations",
            headers=headers,
            json={
                "action": "KEEP_MEMBER",
                "rationale": "diff evidence supports the higher severity",
                "expectedVersion": 1,
                "canonicalFindingId": data["high_finding"],
            },
        )
        assert first.status_code == 200, first.text
        assert first.json()["status"] == "resolved"
        assert first.json()["newVersion"] == 2
        assert first.json()["reused"] is False

        # 同一请求重放：复用既有裁决行，不产生第二条。
        replay = client.post(
            f"/api/change-reviews/sessions/{session_id}/conflicts/{group_id}/arbitrations",
            headers=headers,
            json={
                "action": "KEEP_MEMBER",
                "rationale": "diff evidence supports the higher severity",
                "expectedVersion": 1,
                "canonicalFindingId": data["high_finding"],
            },
        )
        assert replay.json()["reused"] is True

        # 已终结的冲突组必须先 REOPEN。
        blocked = client.post(
            f"/api/change-reviews/sessions/{session_id}/conflicts/{group_id}/arbitrations",
            headers=headers,
            json={"action": "KEEP_ALL", "rationale": "both valid", "expectedVersion": 2},
        )
        assert blocked.status_code == 422, blocked.text

        reopened = client.post(
            f"/api/change-reviews/sessions/{session_id}/conflicts/{group_id}/arbitrations",
            headers=headers,
            json={"action": "REOPEN", "rationale": "new evidence surfaced", "expectedVersion": 2},
        )
        assert reopened.status_code == 200, reopened.text
        assert reopened.json()["status"] == "open"

        # 非成员 Finding 不能作为 KEEP_MEMBER 的规范 Finding。
        invalid = client.post(
            f"/api/change-reviews/sessions/{session_id}/conflicts/{group_id}/arbitrations",
            headers=headers,
            json={
                "action": "KEEP_MEMBER",
                "rationale": "not a member",
                "expectedVersion": 3,
                "canonicalFindingId": str(uuid4()),
            },
        )
        assert invalid.status_code == 400

        history = client.get(
            f"/api/change-reviews/sessions/{session_id}/conflicts/{group_id}/arbitrations",
            headers=headers,
        ).json()
        assert [item["action"] for item in history] == ["KEEP_MEMBER", "REOPEN"]

        # 其他租户看不到该冲突组。
        other = new_tenant("CR Arbitrate Other")
        assert client.get(
            f"/api/change-reviews/sessions/{session_id}/conflicts/{group_id}",
            headers=_headers(other),
        ).status_code == 404


def test_start_rejects_foreign_session():
    account = new_tenant("CR Start Owner")
    tenant_id = account["user"]["tenant_id"]
    db = tenant_db(tenant_id)
    try:
        data = scenario_conflict(db, tenant_id)
    finally:
        db.close()

    with TestClient(app) as client:
        other = new_tenant("CR Start Other")
        response = client.post(
            f"/api/change-reviews/sessions/{data['session_id']}/start",
            headers=_headers(other),
        )
        assert response.status_code == 404


def test_non_uuid_session_id_is_404_not_500():
    """非法 Session ID 必须按「不存在」返回 404。

    id 直接绑定到 UUID 列时，非法字符串会让 psycopg 抛
    InvalidTextRepresentation，变成不带 CORS 头的 500：浏览器只能看到网络
    错误，SSE 客户端会误判为暂时故障而按固定间隔无限重连。
    """
    with TestClient(app) as client:
        account = new_tenant("CR Invalid Id")
        headers = _headers(account)

        assert client.get(
            "/api/change-reviews/sessions/never-exists", headers=headers
        ).status_code == 404
        assert client.get(
            "/api/change-reviews/sessions/never-exists/events", headers=headers
        ).status_code == 404


def test_mark_review_failed_converges_running_session():
    """后台执行整体失败时必须收敛状态，否则会话会永远停在 running。"""
    from services.change_review.service import mark_review_failed

    account = new_tenant("CR Fail")
    tenant_id = account["user"]["tenant_id"]
    db = tenant_db(tenant_id)
    try:
        data = scenario_conflict(db, tenant_id)
        db.execute(
            "UPDATE change_review_sessions SET status='running' WHERE tenant_id=? AND id=?",
            (tenant_id, data["session_id"]),
        )
        db.commit()
        mark_review_failed(
            db,
            tenant_id=tenant_id,
            session_id=data["session_id"],
            error="model gateway unavailable",
        )
        row = db.execute(
            "SELECT status, summary FROM change_review_sessions WHERE tenant_id=? AND id=?",
            (tenant_id, data["session_id"]),
        ).fetchone()
        assert row["status"] == "failed"
        summary = row["summary"]
        if isinstance(summary, str):
            summary = json.loads(summary)
        assert summary["error"] == "model gateway unavailable"

        # 已终结的会话不会被覆盖。
        mark_review_failed(
            db,
            tenant_id=tenant_id,
            session_id=data["session_id"],
            error="second failure",
        )
        again = db.execute(
            "SELECT status FROM change_review_sessions WHERE tenant_id=? AND id=?",
            (tenant_id, data["session_id"]),
        ).fetchone()
        assert again["status"] == "failed"
    finally:
        db.close()


def uuid4() -> str:
    import uuid

    return str(uuid.uuid4())
