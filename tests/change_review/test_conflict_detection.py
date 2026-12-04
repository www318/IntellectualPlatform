"""Batch 2：Finding 冲突检测与分组。

验收点：重复识别、同位置不同问题不合并、严重度/分类/证据/判定冲突、
确定性解决建议、API 查询与租户隔离。
"""
from __future__ import annotations

from types import SimpleNamespace

from services.change_review.conflict import detect_conflicts
from services.change_review.conflict.matcher import title_similarity
from services.change_review.conflict.normalizer import intervals_overlap, normalize_path
from services.change_review.conflict.resolver import resolve_groups


def _finding(finding_id, **overrides):
    defaults = {
        "category": "SECURITY",
        "severity": "HIGH",
        "title": "Missing tenant authorization",
        "description": "",
        "file_path": "services/api.py",
        "start_line": 10,
        "end_line": 12,
        "quote": "resource = repository.get(resource_id)",
        "confidence": 0.8,
        "verification_status": "EVIDENCE_VALID",
    }
    defaults.update(overrides)
    return finding_id, SimpleNamespace(**defaults)


def test_same_issue_is_grouped_as_duplicate():
    groups = detect_conflicts([
        _finding("a"),
        _finding("b", title="Missing tenant authorization check"),
    ])
    duplicates = [group for group in groups if group.conflict_type == "DUPLICATE"]
    assert len(duplicates) == 1
    assert set(duplicates[0].finding_ids()) == {"a", "b"}
    assert duplicates[0].canonical_finding_id == "a"


def test_same_location_different_issue_is_not_merged():
    groups = detect_conflicts([
        _finding("a", category="SECURITY", title="Missing tenant authorization"),
        _finding("b", category="BUG", title="Function does not handle None",
                 quote="value = compute()"),
    ])
    assert groups == []


def test_severity_category_evidence_and_verdict_conflicts():
    groups = detect_conflicts([
        _finding("a", severity="CRITICAL", category="SECURITY", quote="line one"),
        _finding("b", severity="LOW", category="BUG", quote="line two",
                 verification_status="EVIDENCE_INVALID"),
    ])
    types = {group.conflict_type for group in groups}
    assert {"DUPLICATE", "SEVERITY_CONFLICT", "CATEGORY_CONFLICT",
            "EVIDENCE_CONFLICT", "VERDICT_CONFLICT"} <= types


def test_resolver_sets_deterministic_conclusions():
    groups = resolve_groups(detect_conflicts([
        _finding("a", severity="CRITICAL"),
        _finding("b", severity="LOW"),
    ]))
    by_type = {group.conflict_type: group for group in groups}
    assert by_type["DUPLICATE"].resolution == "merge"
    assert by_type["DUPLICATE"].status == "resolved"
    assert by_type["SEVERITY_CONFLICT"].resolution == "needs_review"
    assert by_type["SEVERITY_CONFLICT"].status == "open"
    assert "a" in by_type["SEVERITY_CONFLICT"].resolution_reason


def test_normalizer_paths_and_intervals():
    assert normalize_path("./src\\api.py") == "src/api.py"
    assert intervals_overlap({"start": 1, "end": 3}, {"start": 3, "end": 5})
    assert not intervals_overlap({"start": 1, "end": 2}, {"start": 3, "end": 5})
    assert title_similarity("Missing tenant check", "Missing tenant authorization") >= 0.5


def _two_agent_duplicate(monkeypatch):
    import json as _json
    from conftest import register_account
    from services.model_gateway.client import ChatResult

    class _Client:
        model = "conflict-model"

        def complete(self, messages, *, temperature=None, max_tokens=None):
            system = messages[0]["content"]
            if "Code Review Agent" in system:
                items = [{
                    "category": "BUG", "severity": "HIGH",
                    "title": "Missing null check",
                    "description": "空指针风险", "file_path": "services/api.py",
                    "start_line": 1, "end_line": 1, "quote": "resource = repository.get(resource_id)",
                    "confidence": 0.8,
                }]
            elif "Security Review Agent" in system:
                items = [{
                    "category": "SECURITY", "severity": "LOW",
                    "title": "Missing null check",
                    "description": "缺少空值判断", "file_path": "services/api.py",
                    "start_line": 1, "end_line": 1, "quote": "resource = repository.get(resource_id)",
                    "confidence": 0.7,
                }]
            else:
                items = []
            return ChatResult(
                text=_json.dumps({"findings": items, "summary": "done"}, ensure_ascii=False),
                model=self.model, prompt_tokens=5, completion_tokens=5, latency_ms=1,
            )

    from fastapi.testclient import TestClient
    from services.api import routers
    from services.api.main import app

    original = routers.change_review_sessions.get_chat_client
    routers.change_review_sessions.get_chat_client = lambda: _Client()
    try:
        with TestClient(app) as client:
            account = register_account(
                tenant_name="Conflict Tenant",
                name="Conflict User",
                email="conflict@example.test",
            )
            headers = {"Authorization": f"Bearer {account['access_token']}"}
            digest = client.post(
                "/api/change-reviews/digests",
                headers=headers,
                json={
                    "branch": "conflict", "signature": "sig-c", "stats": {},
                    "files": [{
                        "path": "services/api.py", "status": "modified",
                        "additions": 1, "deletions": 0,
                        "diff": "--- a/services/api.py\n+++ b/services/api.py\n+resource = repository.get(resource_id)\n",
                    }],
                    "batches": [],
                },
            ).json()["id"]
            created = client.post(
                "/api/change-reviews/sessions",
                headers=headers,
                json={"digest_id": digest, "options": {}},
            )
            assert created.status_code == 200, created.text
            session_id = created.json()["review_id"]
            conflicts = client.get(
                f"/api/change-reviews/sessions/{session_id}/conflicts", headers=headers
            ).json()
            assert len(conflicts) >= 1
            duplicate = next(item for item in conflicts if item["conflictType"] == "DUPLICATE")
            assert len(duplicate["members"]) == 2
            assert duplicate["resolution"] == "merge"

            from conftest import register_account as _register
            other = _register(
                tenant_name="Conflict Other Tenant",
                name="Conflict Other User",
                email="conflict-other@example.test",
            )
            assert client.get(
                f"/api/change-reviews/sessions/{session_id}/conflicts",
                headers={"Authorization": f"Bearer {other['access_token']}"},
            ).status_code == 404
    finally:
        routers.change_review_sessions.get_chat_client = original


def test_conflict_groups_are_persisted_and_isolated(monkeypatch):
    _two_agent_duplicate(monkeypatch)
