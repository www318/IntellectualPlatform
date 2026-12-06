"""E2E-05b：交付门禁与人工交付授权。

覆盖：门禁确定性、阻断项分类（可豁免/不可豁免）、APPROVE/WAIVE/REJECT、
乐观指纹、幂等重放与权限边界。
"""
from __future__ import annotations

import uuid

from fastapi.testclient import TestClient

from fixtures.change_review import (
    create_agent,
    create_decision,
    create_finding,
    create_run,
    create_session,
    new_tenant,
    scenario_normal,
    tenant_db,
)
from services.api import database
from services.api.main import app
from services.change_review.validator.service import run_decision_validation
from testlib import issue_token


def _headers(account: dict) -> dict[str, str]:
    return {"Authorization": f"Bearer {account['access_token']}"}


def _second_user(tenant_id: str) -> dict:
    """同一租户内的普通成员（无 admin 角色）。"""
    user_id = str(uuid.uuid4())
    db = database.connect()
    try:
        database.set_tenant_context(db, tenant_id)
        db.execute(
            "INSERT INTO users(id,tenant_id,email,display_name,password_hash) VALUES(?,?,?,?,?)",
            (user_id, tenant_id, f"member-{uuid.uuid4().hex[:8]}@example.test", "Member", "x"),
        )
        db.commit()
    finally:
        db.close()
    return {"access_token": issue_token(user_id, tenant_id), "user": {"id": user_id}}


def _gate(client: TestClient, account: dict, session_id: str) -> dict:
    response = client.get(
        f"/api/change-reviews/sessions/{session_id}/delivery-gate",
        headers=_headers(account),
    )
    assert response.status_code == 200, response.text
    return response.json()


def _authorize(client: TestClient, account: dict, session_id: str, **payload):
    return client.post(
        f"/api/change-reviews/sessions/{session_id}/delivery-gate/authorizations",
        headers=_headers(account),
        json=payload,
    )


def _clean_scenario(db, tenant_id: str) -> dict:
    """无阻断项：MEDIUM 已确认 + 已验证，没有失败 Agent / 冲突 / 人工任务。"""
    session_id, _ = create_session(db, tenant_id)
    run_id = create_run(db, tenant_id, session_id)
    finding_id = create_finding(db, tenant_id, session_id, severity="MEDIUM")
    decision_id = create_decision(
        db, tenant_id, session_id, run_id, finding_id, severity="MEDIUM"
    )
    db.commit()
    run_decision_validation(db, tenant_id, session_id, decision_id)
    db.commit()
    return {"session_id": session_id, "run_id": run_id, "decision_id": decision_id}


def test_ready_gate_can_be_approved_and_new_decisions_invalidate_it():
    account = new_tenant("Gate Approve")
    tenant_id = account["user"]["tenant_id"]
    db = tenant_db(tenant_id)
    try:
        data = _clean_scenario(db, tenant_id)
    finally:
        db.close()

    with TestClient(app) as client:
        gate = _gate(client, account, data["session_id"])
        assert gate["ready"] is True
        assert gate["blockers"] == []
        assert gate["deliveryGranted"] is False
        assert gate["canAuthorize"] is True
        assert gate["allowedActions"] == ["APPROVE", "REJECT"]
        assert len(gate["fingerprint"]) == 64

        approved = _authorize(
            client,
            account,
            data["session_id"],
            action="APPROVE",
            reason="Reviewed the diff and evidence.",
            expectedFingerprint=gate["fingerprint"],
        )
        assert approved.status_code == 200, approved.text
        record = approved.json()["authorization"]
        assert record["action"] == "APPROVE"
        assert record["gateFingerprint"] == gate["fingerprint"]
        assert approved.json()["reused"] is False

        after = _gate(client, account, data["session_id"])
        assert after["deliveryGranted"] is True
        assert after["authorization"]["id"] == record["id"]

        history = client.get(
            f"/api/change-reviews/sessions/{data['session_id']}/delivery-gate/authorizations",
            headers=_headers(account),
        ).json()
        assert history["current"]["id"] == record["id"]
        assert history["deliveryGranted"] is True

        # 授权后产生新的 Decision：指纹变化，旧授权自动失效。
        check = tenant_db(tenant_id)
        try:
            finding_id = create_finding(check, tenant_id, data["session_id"], severity="LOW")
            create_decision(
                check, tenant_id, data["session_id"], data["run_id"], finding_id, severity="LOW"
            )
            check.commit()
        finally:
            check.close()

        changed = _gate(client, account, data["session_id"])
        assert changed["fingerprint"] != gate["fingerprint"]
        assert changed["deliveryGranted"] is False
        assert {item["code"] for item in changed["blockers"]} == {"VALIDATION_MISSING"}


def test_blocking_finding_requires_explicit_waiver():
    account = new_tenant("Gate Waive")
    tenant_id = account["user"]["tenant_id"]
    db = tenant_db(tenant_id)
    try:
        data = scenario_normal(db, tenant_id)
        run_decision_validation(db, tenant_id, data["session_id"], data["decision_id"])
        db.commit()
    finally:
        db.close()

    with TestClient(app) as client:
        gate = _gate(client, account, data["session_id"])
        assert gate["ready"] is False
        assert [item["code"] for item in gate["blockers"]] == ["BLOCKING_FINDINGS"]
        assert gate["blockers"][0]["waivable"] is True
        assert gate["allowedActions"] == ["WAIVE", "REJECT"]

        refused = _authorize(
            client,
            account,
            data["session_id"],
            action="APPROVE",
            reason="Looks fine to me.",
        )
        assert refused.status_code == 409
        assert refused.json()["detail"]["latest"]["blockers"][0]["code"] == "BLOCKING_FINDINGS"

        missing_codes = _authorize(
            client,
            account,
            data["session_id"],
            action="WAIVE",
            reason="Accepted for this release.",
        )
        assert missing_codes.status_code == 422

        waived = _authorize(
            client,
            account,
            data["session_id"],
            action="WAIVE",
            reason="Accepted for this release; fix tracked separately.",
            waivedBlockers=["BLOCKING_FINDINGS"],
        )
        assert waived.status_code == 200, waived.text
        assert waived.json()["authorization"]["waivedBlockers"] == ["BLOCKING_FINDINGS"]
        assert _gate(client, account, data["session_id"])["deliveryGranted"] is True

        # REJECT 随时可以追加，撤销此前的放行。
        rejected = _authorize(
            client,
            account,
            data["session_id"],
            action="REJECT",
            reason="Wait for the follow-up fix.",
        )
        assert rejected.status_code == 200
        assert _gate(client, account, data["session_id"])["deliveryGranted"] is False


def test_non_waivable_blocker_cannot_be_waived():
    account = new_tenant("Gate Missing")
    tenant_id = account["user"]["tenant_id"]
    db = tenant_db(tenant_id)
    try:
        data = scenario_normal(db, tenant_id)
    finally:
        db.close()

    with TestClient(app) as client:
        gate = _gate(client, account, data["session_id"])
        assert [item["code"] for item in gate["blockers"]] == ["VALIDATION_MISSING"]
        assert gate["blockers"][0]["waivable"] is False
        assert gate["allowedActions"] == ["REJECT"]

        response = _authorize(
            client,
            account,
            data["session_id"],
            action="WAIVE",
            reason="Skip validation for now.",
            waivedBlockers=["VALIDATION_MISSING"],
        )
        assert response.status_code == 422


def test_failed_agent_is_a_waivable_blocker():
    account = new_tenant("Gate Agents")
    tenant_id = account["user"]["tenant_id"]
    db = tenant_db(tenant_id)
    try:
        data = _clean_scenario(db, tenant_id)
        create_agent(db, tenant_id, data["session_id"], role="security", status="failed")
        db.commit()
    finally:
        db.close()

    with TestClient(app) as client:
        gate = _gate(client, account, data["session_id"])
        assert gate["ready"] is False
        assert [item["code"] for item in gate["blockers"]] == ["AGENTS_FAILED"]
        assert gate["blockers"][0]["items"] == ["security"]
        assert gate["allowedActions"] == ["WAIVE", "REJECT"]


def test_stale_fingerprint_and_idempotent_replay():
    account = new_tenant("Gate Stale")
    tenant_id = account["user"]["tenant_id"]
    db = tenant_db(tenant_id)
    try:
        data = _clean_scenario(db, tenant_id)
    finally:
        db.close()

    with TestClient(app) as client:
        stale = _authorize(
            client,
            account,
            data["session_id"],
            action="APPROVE",
            reason="Approve stale snapshot.",
            expectedFingerprint="0" * 64,
        )
        assert stale.status_code == 409
        assert len(stale.json()["detail"]["latest"]["fingerprint"]) == 64

        payload = {
            "action": "APPROVE",
            "reason": "Reviewed the diff and evidence.",
        }
        first = _authorize(client, account, data["session_id"], **payload)
        second = _authorize(client, account, data["session_id"], **payload)
        assert first.status_code == 200 and second.status_code == 200
        assert second.json()["reused"] is True
        assert second.json()["authorization"]["id"] == first.json()["authorization"]["id"]

    check = database.connect(tenant_id)
    try:
        row = check.execute(
            "SELECT COUNT(*) AS n FROM change_review_delivery_authorizations "
            "WHERE tenant_id=? AND session_id=?",
            (tenant_id, data["session_id"]),
        ).fetchone()
        assert row["n"] == 1
    finally:
        check.close()


def test_only_admin_or_session_creator_can_authorize():
    account = new_tenant("Gate Perm")
    tenant_id = account["user"]["tenant_id"]
    db = tenant_db(tenant_id)
    try:
        data = _clean_scenario(db, tenant_id)
    finally:
        db.close()
    member = _second_user(tenant_id)

    with TestClient(app) as client:
        gate = _gate(client, member, data["session_id"])
        assert gate["canAuthorize"] is False
        assert gate["allowedActions"] == []
        denied = _authorize(
            client, member, data["session_id"], action="APPROVE", reason="Ship it."
        )
        assert denied.status_code == 403


def test_zero_finding_review_is_ready_without_fixture_decisions():
    """G-01：干净变更不应被 NO_DECISIONS 永久挡住。

    会话 completed、没有任何 Finding、也没有 Decision 时，门禁应直接 ready；
    是否交付仍由人工 APPROVE 决定（门禁只负责不制造死锁）。
    """
    account = new_tenant("Gate Zero Finding")
    tenant_id = account["user"]["tenant_id"]
    db = tenant_db(tenant_id)
    try:
        session_id, _ = create_session(db, tenant_id)
        db.commit()
    finally:
        db.close()

    with TestClient(app) as client:
        gate = _gate(client, account, session_id)
        assert gate["ready"] is True, gate
        assert gate["blockers"] == []
        assert gate["summary"]["decisions"] == 0
        assert gate["summary"]["reviewFindings"] == 0
        assert gate["allowedActions"] == ["APPROVE", "REJECT"]

        approved = _authorize(
            client,
            account,
            session_id,
            action="APPROVE",
            reason="零 Finding：人工确认可交付",
            expectedFingerprint=gate["fingerprint"],
        )
        assert approved.status_code == 200, approved.text
        assert approved.json()["authorization"]["action"] == "APPROVE"


def test_findings_without_decisions_still_block_delivery():
    """有 Finding 却没有裁决时仍然阻断：这条约束不能因为 G-01 被放宽。"""
    account = new_tenant("Gate Finding No Decision")
    tenant_id = account["user"]["tenant_id"]
    db = tenant_db(tenant_id)
    try:
        session_id, _ = create_session(db, tenant_id)
        create_finding(db, tenant_id, session_id, severity="LOW")
        db.commit()
    finally:
        db.close()

    with TestClient(app) as client:
        gate = _gate(client, account, session_id)
        assert gate["ready"] is False
        assert [item["code"] for item in gate["blockers"]] == ["NO_DECISIONS"]
        assert gate["summary"]["reviewFindings"] == 1
        assert gate["summary"]["decisions"] == 0


def test_unfinished_zero_finding_session_still_blocks():
    account = new_tenant("Gate Zero Finding Unfinished")
    tenant_id = account["user"]["tenant_id"]
    db = tenant_db(tenant_id)
    try:
        session_id, _ = create_session(db, tenant_id, status="prepared")
        db.commit()
    finally:
        db.close()

    with TestClient(app) as client:
        gate = _gate(client, account, session_id)
        assert gate["ready"] is False
        assert [item["code"] for item in gate["blockers"]] == ["SESSION_NOT_FINISHED"]
