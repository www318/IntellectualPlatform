"""B3-08-01：Conflict List / Detail API 与逐级归属校验。"""
from __future__ import annotations

import uuid

from fastapi.testclient import TestClient

from fixtures.change_review import (
    create_conflict,
    create_decision,
    create_finding,
    create_resolution,
    create_run,
    create_session,
    new_tenant,
    tenant_db,
)
from services.api.main import app


def _headers(account: dict) -> dict[str, str]:
    return {"Authorization": f"Bearer {account['access_token']}"}


def test_conflict_detail_returns_members_decisions_evidence_and_resolutions():
    account = new_tenant("Conflict Detail")
    tenant_id = account["user"]["tenant_id"]
    db = tenant_db(tenant_id)
    try:
        session_id, _ = create_session(db, tenant_id)
        run_id = create_run(db, tenant_id, session_id)
        high = create_finding(db, tenant_id, session_id, severity="HIGH")
        low = create_finding(db, tenant_id, session_id, severity="LOW", title="Minor")
        high_decision = create_decision(db, tenant_id, session_id, run_id, high)
        create_decision(db, tenant_id, session_id, run_id, low, verdict="REJECTED")
        group_id = create_conflict(db, tenant_id, session_id, [high, low])
        create_resolution(
            db,
            tenant_id,
            session_id,
            run_id,
            group_id,
            members=[
                {"finding_id": high, "suggested_severity": "HIGH"},
                {"finding_id": low, "suggested_severity": "LOW"},
            ],
        )
        db.commit()
    finally:
        db.close()

    with TestClient(app) as client:
        response = client.get(
            f"/api/change-reviews/sessions/{session_id}/conflicts/{group_id}",
            headers=_headers(account),
        )
        assert response.status_code == 200, response.text
        payload = response.json()
        assert payload["id"] == group_id
        assert payload["sessionId"] == session_id
        assert payload["memberCount"] == 2
        assert len(payload["members"]) == 2
        member = next(item for item in payload["members"] if item["findingId"] == high)
        assert member["finding"]["severity"] == "HIGH"
        assert [d["id"] for d in member["decisions"]] == [high_decision]
        assert member["decisions"][0]["stage"] == "PROPOSED"
        assert member["evidence"], "成员证据应随详情返回"
        assert member["evidence"][0]["quote"] == "verify(user)"
        assert payload["resolutions"][0]["resolution"] == "severity_adopted"
        assert len(payload["resolutions"][0]["members"]) == 2
        assert payload["resolutionHistory"] == payload["resolutions"]
        # Reviewer 原始响应永不返回
        assert "rawResponse" not in response.text


def test_conflict_without_resolution_reports_empty_history():
    account = new_tenant("Conflict Open")
    tenant_id = account["user"]["tenant_id"]
    db = tenant_db(tenant_id)
    try:
        session_id, _ = create_session(db, tenant_id)
        run_id = create_run(db, tenant_id, session_id)
        finding = create_finding(db, tenant_id, session_id)
        create_decision(db, tenant_id, session_id, run_id, finding)
        group_id = create_conflict(db, tenant_id, session_id, [finding])
        db.commit()
    finally:
        db.close()

    with TestClient(app) as client:
        payload = client.get(
            f"/api/change-reviews/sessions/{session_id}/conflicts/{group_id}",
            headers=_headers(account),
        ).json()
        assert payload["resolutions"] == []
        assert payload["resolutionHistory"] == []
        assert payload["status"] == "open"


def test_conflict_list_supports_status_filter_and_pagination():
    account = new_tenant("Conflict List")
    tenant_id = account["user"]["tenant_id"]
    db = tenant_db(tenant_id)
    try:
        session_id, _ = create_session(db, tenant_id)
        run_id = create_run(db, tenant_id, session_id)
        finding = create_finding(db, tenant_id, session_id)
        create_decision(db, tenant_id, session_id, run_id, finding)
        first = create_conflict(db, tenant_id, session_id, [finding], conflict_type="a_type")
        second = create_conflict(db, tenant_id, session_id, [finding], conflict_type="b_type")
        db.commit()
    finally:
        db.close()

    with TestClient(app) as client:
        headers = _headers(account)
        all_items = client.get(
            f"/api/change-reviews/sessions/{session_id}/conflicts", headers=headers
        ).json()
        assert [item["id"] for item in all_items] == [first, second]
        assert all_items[0]["members"][0]["findingId"] == finding

        page = client.get(
            f"/api/change-reviews/sessions/{session_id}/conflicts?limit=1&offset=1",
            headers=headers,
        ).json()
        assert [item["id"] for item in page] == [second]

        filtered = client.get(
            f"/api/change-reviews/sessions/{session_id}/conflicts?status=open", headers=headers
        ).json()
        assert len(filtered) == 2


def test_conflict_reads_hide_forged_ids_and_other_tenants():
    owner = new_tenant("Conflict Owner")
    outsider = new_tenant("Conflict Outsider")
    tenant_id = owner["user"]["tenant_id"]
    db = tenant_db(tenant_id)
    try:
        session_id, _ = create_session(db, tenant_id)
        run_id = create_run(db, tenant_id, session_id)
        finding = create_finding(db, tenant_id, session_id)
        create_decision(db, tenant_id, session_id, run_id, finding)
        group_id = create_conflict(db, tenant_id, session_id, [finding])
        db.commit()
    finally:
        db.close()

    with TestClient(app) as client:
        headers = _headers(owner)
        assert client.get(
            f"/api/change-reviews/sessions/{uuid.uuid4()}/conflicts/{group_id}", headers=headers
        ).status_code == 404
        assert client.get(
            f"/api/change-reviews/sessions/{session_id}/conflicts/{uuid.uuid4()}", headers=headers
        ).status_code == 404
        assert client.get(
            f"/api/change-reviews/sessions/{session_id}/conflicts/{group_id}",
            headers=_headers(outsider),
        ).status_code == 404
        assert client.get(
            f"/api/change-reviews/sessions/{session_id}/conflicts/{group_id}"
        ).status_code == 401


def test_conflict_detail_does_not_leak_foreign_findings_into_members():
    """成员 Finding 属于其他会话时，详情不得返回该 Finding 内容。"""
    account = new_tenant("Conflict Scope")
    tenant_id = account["user"]["tenant_id"]
    db = tenant_db(tenant_id)
    try:
        session_a, _ = create_session(db, tenant_id)
        session_b, _ = create_session(db, tenant_id)
        run_a = create_run(db, tenant_id, session_a)
        own = create_finding(db, tenant_id, session_a)
        create_decision(db, tenant_id, session_a, run_a, own)
        foreign = create_finding(db, tenant_id, session_b, title="Other session finding")
        group_id = create_conflict(db, tenant_id, session_a, [own, foreign])
        db.commit()
    finally:
        db.close()

    with TestClient(app) as client:
        payload = client.get(
            f"/api/change-reviews/sessions/{session_a}/conflicts/{group_id}",
            headers=_headers(account),
        ).json()
        by_id = {item["findingId"]: item for item in payload["members"]}
        assert by_id[own]["finding"]["title"] == "Missing authorization"
        assert by_id[foreign]["finding"] is None, "跨会话 Finding 不返回内容"
        assert by_id[foreign]["decisions"] == []
