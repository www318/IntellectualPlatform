"""Batch 1：Finding 统一契约与版本历史。

验收点：原始 Agent 输出不可覆盖、修改产生新版本、乐观锁拒绝陈旧写入、
租户隔离、原有 Finding 查询接口保持兼容。
"""
from __future__ import annotations

import json

from testlib import register_account
from services.model_gateway.client import ChatResult

DIFF = (
    "--- a/services/api.py\n+++ b/services/api.py\n"
    "+resource = repository.get(resource_id)\n+return resource\n"
)
FINDING = {
    "category": "SECURITY",
    "severity": "HIGH",
    "title": "Missing tenant authorization",
    "description": "资源读取未显示租户约束",
    "file_path": "services/api.py",
    "start_line": 1,
    "end_line": 1,
    "quote": "resource = repository.get(resource_id)",
    "confidence": 0.8,
    "reasoning": "可能存在跨租户访问，需要人工复核",
    "recommendation": "确认 Repository 是否施加 tenant_id 约束",
}


class _OneFindingClient:
    model = "batch1-model"

    def complete(self, messages, *, temperature=None, max_tokens=None):
        system = messages[0]["content"]
        findings = [FINDING] if "Code Review Agent" in system else []
        return ChatResult(
            text=json.dumps({"findings": findings, "summary": "完成"}, ensure_ascii=False),
            model=self.model,
            prompt_tokens=10,
            completion_tokens=5,
            latency_ms=2,
        )


def _headers(account):
    return {"Authorization": f"Bearer {account['access_token']}"}


def _create_session(client, headers):
    digest = client.post(
        "/api/change-reviews/digests",
        headers=headers,
        json={
            "branch": "batch1",
            "signature": "sig-batch1",
            "stats": {"total": 1, "included": 1},
            "files": [
                {
                    "path": "services/api.py",
                    "status": "modified",
                    "additions": 2,
                    "deletions": 0,
                    "diff": DIFF,
                }
            ],
            "batches": [],
        },
    ).json()["id"]
    created = client.post(
        "/api/change-reviews/sessions",
        headers=headers,
        json={"digest_id": digest, "options": {}},
    )
    assert created.status_code == 200, created.text
    return created.json()["review_id"]


def test_finding_contract_and_version_history(monkeypatch, db_rows):
    from fastapi.testclient import TestClient
    from services.api import routers
    from services.api.main import app

    monkeypatch.setattr(
        routers.change_review_sessions, "get_chat_client", lambda: _OneFindingClient()
    )

    with TestClient(app) as client:
        account = register_account(
            tenant_name="Batch1 Tenant",
            name="Batch1 User",
            email="batch1@example.test",
        )
        headers = _headers(account)
        session_id = _create_session(client, headers)

        findings = client.get(
            f"/api/change-reviews/sessions/{session_id}/findings", headers=headers
        ).json()
        assert len(findings) == 1
        finding = findings[0]
        assert finding["title"] == FINDING["title"]
        # 版本 1 是 Agent 原始输出，版本 2 是系统去重时写入 canonical_finding_id。
        assert finding["version"] == 2
        assert finding["status"] == "validated"
        assert finding["rawPayload"]["severity"] == "HIGH"
        assert finding["evidence"]["status"] == "EVIDENCE_VALID"

        versions = client.get(
            f"/api/change-reviews/sessions/{session_id}/findings/{finding['id']}/versions",
            headers=headers,
        ).json()
        assert len(versions) == 2
        assert [item["version"] for item in versions] == [1, 2]
        assert versions[0]["snapshot"]["severity"] == "HIGH"
        assert versions[0]["snapshot"]["raw_payload"]["title"] == FINDING["title"]
        assert versions[1]["reason"] == "deduplication"

        amended = client.patch(
            f"/api/change-reviews/sessions/{session_id}/findings/{finding['id']}",
            headers=headers,
            json={
                "expected_version": 2,
                "changes": {"severity": "MEDIUM", "reviewer_decision": "DISPUTED"},
                "reason": "Impact is limited",
            },
        )
        assert amended.status_code == 200, amended.text
        assert amended.json()["version"] == 3

        versions = client.get(
            f"/api/change-reviews/sessions/{session_id}/findings/{finding['id']}/versions",
            headers=headers,
        ).json()
        assert [item["version"] for item in versions] == [1, 2, 3]
        assert versions[0]["snapshot"]["severity"] == "HIGH"
        assert versions[2]["snapshot"]["severity"] == "MEDIUM"
        assert versions[2]["snapshot"]["reviewer_decision"] == "DISPUTED"
        assert versions[2]["reason"] == "Impact is limited"

        current = client.get(
            f"/api/change-reviews/sessions/{session_id}/findings", headers=headers
        ).json()[0]
        assert current["severity"] == "MEDIUM"
        assert current["version"] == 3
        assert current["rawPayload"]["severity"] == "HIGH"

        # 陈旧版本写入必须被拒绝，且不产生新版本。
        stale = client.patch(
            f"/api/change-reviews/sessions/{session_id}/findings/{finding['id']}",
            headers=headers,
            json={"expected_version": 1, "changes": {"severity": "LOW"}},
        )
        assert stale.status_code == 409
        assert len(
            client.get(
                f"/api/change-reviews/sessions/{session_id}/findings/{finding['id']}/versions",
                headers=headers,
            ).json()
        ) == 3

        # 不同租户不能读取该 Finding 的版本历史。
        other = register_account(
            tenant_name="Batch1 Other Tenant",
            name="Batch1 Other User",
            email="batch1-other@example.test",
        )
        assert client.get(
            f"/api/change-reviews/sessions/{session_id}/findings/{finding['id']}/versions",
            headers=_headers(other),
        ).status_code == 404

        # 不允许的字段写入返回 400，不改变当前记录。
        bad = client.patch(
            f"/api/change-reviews/sessions/{session_id}/findings/{finding['id']}",
            headers=headers,
            json={"expected_version": 3, "changes": {"tenant_id": "fake"}},
        )
        assert bad.status_code == 400


def test_version_schema_contract(db_rows):
    columns = {
        row["column_name"]
        for row in db_rows.execute(
            "SELECT column_name FROM information_schema.columns "
            "WHERE table_name='change_review_finding_versions'"
        ).fetchall()
    }
    assert {
        "id", "tenant_id", "finding_id", "version", "snapshot", "reason",
        "created_by", "created_at",
    } <= columns

    findings_columns = {
        row["column_name"]
        for row in db_rows.execute(
            "SELECT column_name FROM information_schema.columns "
            "WHERE table_name='change_review_findings'"
        ).fetchall()
    }
    assert {
        "source_agent_id", "canonical_finding_id", "reviewer_decision",
        "status", "evidence", "raw_payload", "version",
    } <= findings_columns

    policies = db_rows.execute(
        "SELECT policyname FROM pg_policies WHERE tablename='change_review_finding_versions'"
    ).fetchall()
    assert any(row["policyname"] == "tenant_isolation" for row in policies)


def test_layered_finding_models_keep_sources_separate():
    from services.change_review.schemas import (
        RawFinding,
        ReviewedFinding,
        ValidatedFinding,
    )

    raw = RawFinding(agent_id="agent-1", title="原始判断", severity="HIGH")
    validated = ValidatedFinding(
        **raw.model_dump(), evidence_status="EVIDENCE_VALID", evidence={"quote": "x"}
    )
    reviewed = ReviewedFinding(
        **validated.model_dump(), decision="DISPUTED", reviewed_severity="MEDIUM"
    )
    assert raw.severity == "HIGH"
    assert validated.evidence_status == "EVIDENCE_VALID"
    assert reviewed.decision == "DISPUTED"
    assert reviewed.reviewed_severity == "MEDIUM"
