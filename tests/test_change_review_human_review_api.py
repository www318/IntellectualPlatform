"""B3-08-02/03/05/06：Human Review 领域、并发、幂等与审计。"""
from __future__ import annotations

import threading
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
    scenario_normal,
    tenant_db,
)
from services.api import database
from services.api.main import app
from services.change_review.human_review import service as review_service
from services.change_review.human_review.exceptions import VersionConflict
from testlib import issue_token


def _headers(account: dict) -> dict[str, str]:
    return {"Authorization": f"Bearer {account['access_token']}"}


def _second_user(tenant_id: str, *, admin: bool = False) -> dict:
    """在同一租户内再建一个用户（可选 admin 角色）。"""
    user_id = str(uuid.uuid4())
    db = database.connect()
    try:
        database.set_tenant_context(db, tenant_id)
        db.execute(
            "INSERT INTO users(id,tenant_id,email,display_name,password_hash) VALUES(?,?,?,?,?)",
            (user_id, tenant_id, f"second-{uuid.uuid4().hex[:8]}@example.test", "Second", "x"),
        )
        if admin:
            role = db.execute(
                "SELECT id FROM roles WHERE tenant_id=? AND name='admin'", (tenant_id,)
            ).fetchone()
            db.execute(
                "INSERT INTO user_roles(tenant_id,user_id,role_id) VALUES(?,?,?)",
                (tenant_id, user_id, str(role["id"])),
            )
        db.commit()
    finally:
        db.close()
    return {
        "access_token": issue_token(user_id, tenant_id),
        "user": {"id": user_id, "tenant_id": tenant_id},
    }


def _assignment(client: TestClient, account: dict, session_id: str, decision_id: str, **extra):
    body = {"decisionId": decision_id, **extra}
    return client.post(
        f"/api/change-reviews/sessions/{session_id}/human-reviews",
        headers=_headers(account),
        json=body,
    )


def _submit(
    client: TestClient,
    account: dict,
    session_id: str,
    assignment_id: str,
    *,
    verdict: str = "ACCEPT",
    reason: str = "Reviewed the supporting evidence.",
    expected_version: int = 1,
    idempotency_key: str | None = None,
):
    headers = _headers(account)
    if idempotency_key:
        headers["Idempotency-Key"] = idempotency_key
    return client.post(
        f"/api/change-reviews/sessions/{session_id}/human-reviews/{assignment_id}/decisions",
        headers=headers,
        json={"verdict": verdict, "reason": reason, "expectedVersion": expected_version},
    )


def test_accept_creates_human_decision_without_touching_proposed_stage():
    account = new_tenant("Review Accept")
    tenant_id = account["user"]["tenant_id"]
    db = tenant_db(tenant_id)
    try:
        data = scenario_normal(db, tenant_id)
    finally:
        db.close()

    with TestClient(app) as client:
        created = _assignment(client, account, data["session_id"], data["decision_id"])
        assert created.status_code == 201, created.text
        assignment = created.json()
        assert assignment["status"] == "PENDING"
        assert assignment["version"] == 1

        response = _submit(
            client, account, data["session_id"], assignment["id"], idempotency_key="accept-1"
        )
        assert response.status_code == 200, response.text
        payload = response.json()
        assert payload["assignment"]["status"] == "APPROVED"
        assert payload["assignment"]["version"] == 2
        assert payload["humanDecision"]["verdict"] == "ACCEPT"
        assert payload["humanDecision"]["actorUserId"] == account["user"]["id"]
        assert len(payload["history"]) == 1
        assert payload["history"][0]["previousVerdict"] is None
        assert payload["history"][0]["newVerdict"] == "ACCEPT"
        # 人工 ACCEPT 只是审核意见：源决策仍保持 PROPOSED，VALIDATED 由 Validator 追加。
        assert payload["validation"]["status"] == "COMPLETED"
        assert payload["validation"]["result"] == "VALIDATED"

        source = client.get(
            f"/api/change-reviews/sessions/{data['session_id']}/decisions/{data['decision_id']}",
            headers=_headers(account),
        ).json()
        assert source["decision"]["stage"] == "PROPOSED"
        assert source["validationHistory"][0]["result"] == "VALIDATED"
        assert source["humanDecisions"][0]["verdict"] == "ACCEPT"

        detail = client.get(
            f"/api/change-reviews/sessions/{data['session_id']}/human-reviews/{assignment['id']}",
            headers=_headers(account),
        ).json()
        assert detail["canSubmit"] is False
        assert detail["finding"]["title"] == "Missing authorization"
        assert len(detail["evidence"]) == 2
        assert detail["audit"][0]["action"] == "assignment_created"
        assert detail["audit"][-1]["action"] == "verdict_submitted"
        assert "rawResponse" not in str(detail)


def test_reject_does_not_trigger_validation():
    account = new_tenant("Review Reject")
    tenant_id = account["user"]["tenant_id"]
    db = tenant_db(tenant_id)
    try:
        data = scenario_normal(db, tenant_id)
    finally:
        db.close()

    with TestClient(app) as client:
        assignment = _assignment(client, account, data["session_id"], data["decision_id"]).json()
        payload = _submit(
            client, account, data["session_id"], assignment["id"], verdict="REJECT", reason="Wrong."
        ).json()
        assert payload["assignment"]["status"] == "REJECTED"
        assert payload["validation"]["status"] == "NOT_TRIGGERED"
        detail = client.get(
            f"/api/change-reviews/sessions/{data['session_id']}/decisions/{data['decision_id']}",
            headers=_headers(account),
        ).json()
        assert detail["validationHistory"] == []


def test_request_revision_then_resubmit_produces_version_chain():
    account = new_tenant("Review Revision")
    tenant_id = account["user"]["tenant_id"]
    db = tenant_db(tenant_id)
    try:
        data = scenario_normal(db, tenant_id)
    finally:
        db.close()

    with TestClient(app) as client:
        assignment = _assignment(client, account, data["session_id"], data["decision_id"]).json()
        first = _submit(
            client,
            account,
            data["session_id"],
            assignment["id"],
            verdict="REQUEST_REVISION",
            reason="Need more evidence.",
        ).json()
        assert first["assignment"]["status"] == "NEEDS_CHANGES"
        second = _submit(
            client,
            account,
            data["session_id"],
            assignment["id"],
            verdict="ACCEPT",
            reason="Evidence added.",
            expected_version=2,
        ).json()
        assert second["assignment"]["status"] == "APPROVED"
        assert second["assignment"]["version"] == 3
        assert [item["newVersion"] for item in second["history"]] == [2, 3]
        assert second["history"][1]["previousVerdict"] == "REQUEST_REVISION"
        assert second["history"][1]["newVerdict"] == "ACCEPT"


def test_duplicate_open_assignment_is_rejected():
    account = new_tenant("Review Dup")
    tenant_id = account["user"]["tenant_id"]
    db = tenant_db(tenant_id)
    try:
        data = scenario_normal(db, tenant_id)
    finally:
        db.close()

    with TestClient(app) as client:
        assert _assignment(client, account, data["session_id"], data["decision_id"]).status_code == 201
        assert _assignment(client, account, data["session_id"], data["decision_id"]).status_code == 409


def test_stale_version_returns_409_with_latest_state():
    account = new_tenant("Review Stale")
    tenant_id = account["user"]["tenant_id"]
    db = tenant_db(tenant_id)
    try:
        data = scenario_normal(db, tenant_id)
    finally:
        db.close()

    with TestClient(app) as client:
        assignment = _assignment(client, account, data["session_id"], data["decision_id"]).json()
        # 模拟另一个审核人已经推进了版本（同一任务仍可提交）。
        other = database.connect(tenant_id)
        try:
            other.execute(
                "UPDATE change_review_review_assignments SET version=2 WHERE tenant_id=? AND id=?",
                (tenant_id, assignment["id"]),
            )
            other.commit()
        finally:
            other.close()

        response = _submit(client, account, data["session_id"], assignment["id"])
        assert response.status_code == 409, response.text
        detail = response.json()["detail"]
        assert detail["latest"]["version"] == 2
        assert detail["latest"]["status"] == "PENDING"


def test_concurrent_submissions_allow_exactly_one_winner():
    account = new_tenant("Review Race")
    tenant_id = account["user"]["tenant_id"]
    db = tenant_db(tenant_id)
    try:
        data = scenario_normal(db, tenant_id)
    finally:
        db.close()

    with TestClient(app) as client:
        assignment = _assignment(client, account, data["session_id"], data["decision_id"]).json()

    barrier = threading.Barrier(2)
    results: list[tuple[str, object]] = []
    lock = threading.Lock()

    def worker(index: int) -> None:
        connection = database.connect(tenant_id)
        try:
            barrier.wait(timeout=5)
            outcome = review_service.submit_verdict(
                connection,
                tenant_id=tenant_id,
                session_id=data["session_id"],
                assignment_id=assignment["id"],
                actor_user_id=account["user"]["id"],
                verdict="REJECT",
                reason=f"concurrent {index}",
                expected_version=1,
                idempotency_key=f"race-{index}",
            )
            with lock:
                results.append(("ok", outcome))
        except VersionConflict as error:
            with lock:
                results.append(("conflict", error))
        finally:
            connection.close()

    threads = [threading.Thread(target=worker, args=(index,)) for index in (1, 2)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=20)

    assert [kind for kind, _ in results].count("ok") == 1
    assert [kind for kind, _ in results].count("conflict") == 1

    check = database.connect(tenant_id)
    try:
        rows = check.execute(
            "SELECT COUNT(*) AS n FROM change_review_review_assignments WHERE tenant_id=? AND id=?",
            (tenant_id, assignment["id"]),
        ).fetchone()
        assert rows["n"] == 1
        decisions = check.execute(
            "SELECT COUNT(*) AS n FROM change_review_human_decisions "
            "WHERE tenant_id=? AND assignment_id=?",
            (tenant_id, assignment["id"]),
        ).fetchone()
        assert decisions["n"] == 1, "并发下只允许一条人工裁决"
    finally:
        check.close()


def test_idempotent_replay_returns_original_result():
    account = new_tenant("Review Idem")
    tenant_id = account["user"]["tenant_id"]
    db = tenant_db(tenant_id)
    try:
        data = scenario_normal(db, tenant_id)
    finally:
        db.close()

    with TestClient(app) as client:
        assignment = _assignment(client, account, data["session_id"], data["decision_id"]).json()
        first = _submit(
            client, account, data["session_id"], assignment["id"], idempotency_key="same-key"
        ).json()
        second = _submit(
            client, account, data["session_id"], assignment["id"], idempotency_key="same-key"
        ).json()
        assert second["replayed"] is True
        assert second["humanDecision"]["id"] == first["humanDecision"]["id"]
        assert second["assignment"]["version"] == first["assignment"]["version"]

        conflict = _submit(
            client,
            account,
            data["session_id"],
            assignment["id"],
            verdict="REJECT",
            idempotency_key="same-key",
        )
        assert conflict.status_code == 409

    check = database.connect(tenant_id)
    try:
        count = check.execute(
            "SELECT COUNT(*) AS n FROM change_review_human_decisions "
            "WHERE tenant_id=? AND assignment_id=?",
            (tenant_id, assignment["id"]),
        ).fetchone()
        assert count["n"] == 1
    finally:
        check.close()


def test_queue_exposes_real_assignment_and_submit_permission():
    """队列必须给出可提交的 assignment；审批后 canSubmit 立即回落。"""
    account = new_tenant("Review Queue")
    tenant_id = account["user"]["tenant_id"]
    db = tenant_db(tenant_id)
    try:
        session_id, _ = create_session(db, tenant_id)
        run_id = create_run(db, tenant_id, session_id)
        finding_id = create_finding(db, tenant_id, session_id)
        decision_id = create_decision(
            db, tenant_id, session_id, run_id, finding_id, verdict="NEEDS_HUMAN"
        )
        db.commit()
    finally:
        db.close()

    with TestClient(app) as client:
        queue = client.get(
            f"/api/change-reviews/sessions/{session_id}/human-decisions",
            headers=_headers(account),
        ).json()
        assert queue["canSubmit"] is False
        assert queue["canCreateAssignment"] is True
        item = next(row for row in queue["items"] if row["decisionId"] == decision_id)
        assert item["assignment"] is None
        assert item["canCreateAssignment"] is True

        assignment = _assignment(client, account, session_id, decision_id).json()
        queue = client.get(
            f"/api/change-reviews/sessions/{session_id}/human-decisions",
            headers=_headers(account),
        ).json()
        assert queue["canSubmit"] is True
        item = next(row for row in queue["items"] if row["decisionId"] == decision_id)
        assert item["assignment"]["id"] == assignment["id"]
        assert item["assignment"]["version"] == 1
        assert item["canSubmit"] is True
        assert item["canCreateAssignment"] is False

        submitted = _submit(
            client,
            account,
            session_id,
            assignment["id"],
            reason="Evidence is enough for a human decision.",
        )
        assert submitted.status_code == 200, submitted.text
        assert submitted.json()["validation"]["status"] == "COMPLETED"

        queue = client.get(
            f"/api/change-reviews/sessions/{session_id}/human-decisions",
            headers=_headers(account),
        ).json()
        item = next(row for row in queue["items"] if row["decisionId"] == decision_id)
        assert item["humanDecisions"][-1]["verdict"] == "ACCEPT"
        assert item["humanDecisions"][-1]["resolutionId"] is None
        assert item["assignment"] is None
        assert item["canSubmit"] is False
        assert queue["canSubmit"] is False


def test_conflict_human_review_packet_apply_and_validation():
    """NEEDS_HUMAN 冲突裁决：复核包 -> 人工动作 -> 自动验证 -> 门禁收敛。"""
    account = new_tenant("Review Conflict")
    tenant_id = account["user"]["tenant_id"]
    db = tenant_db(tenant_id)
    try:
        session_id, _ = create_session(db, tenant_id)
        run_id = create_run(db, tenant_id, session_id)
        high = create_finding(db, tenant_id, session_id, severity="HIGH")
        low = create_finding(
            db, tenant_id, session_id, severity="LOW", title="Minor auth overhead"
        )
        high_decision = create_decision(
            db, tenant_id, session_id, run_id, high, verdict="NEEDS_HUMAN"
        )
        create_decision(db, tenant_id, session_id, run_id, low, verdict="NEEDS_HUMAN")
        group_id = create_conflict(db, tenant_id, session_id, [high, low])
        resolution_id = create_resolution(
            db,
            tenant_id,
            session_id,
            run_id,
            group_id,
            resolution="needs_human",
            status="NEEDS_HUMAN",
            members=[
                {"finding_id": high, "suggested_verdict": "CONFIRMED", "reason": "token"},
                {"finding_id": low, "suggested_verdict": "REJECTED", "reason": "overhead"},
            ],
        )
        db.commit()
    finally:
        db.close()

    with TestClient(app) as client:
        queue = client.get(
            f"/api/change-reviews/sessions/{session_id}/conflict-resolutions",
            headers=_headers(account),
        ).json()
        assert [item["resolutionId"] for item in queue["items"]] == [resolution_id]

        before = client.get(
            f"/api/change-reviews/sessions/{session_id}/delivery-gate",
            headers=_headers(account),
        ).json()
        codes = {item["code"] for item in before["blockers"]}
        assert "CONFLICTS_NEEDS_HUMAN" in codes
        assert "NEEDS_HUMAN_DECISIONS" in codes

        packet = client.get(
            f"/api/change-reviews/sessions/{session_id}/conflict-resolutions/"
            f"{resolution_id}/human-review",
            headers=_headers(account),
        ).json()
        assert packet["status"] == "NEEDS_HUMAN"
        assert len(packet["members"]) == 2
        member_decisions = {item["findingId"]: item["decisionId"] for item in packet["members"]}
        assert member_decisions[high] == high_decision

        bad = client.post(
            f"/api/change-reviews/sessions/{session_id}/conflict-resolutions/"
            f"{resolution_id}/human-decisions",
            headers=_headers(account),
            json={
                "decisionId": str(uuid.uuid4()),
                "action": "OVERRIDE",
                "newDecision": "CONFIRMED",
                "reason": "tampered",
            },
        )
        assert bad.status_code == 400

        applied = client.post(
            f"/api/change-reviews/sessions/{session_id}/conflict-resolutions/"
            f"{resolution_id}/human-decisions",
            headers=_headers(account),
            json={
                "decisionId": high_decision,
                "action": "OVERRIDE",
                "newDecision": "CONFIRMED",
                "reason": "Severity HIGH is correct; token is not verified.",
            },
        )
        assert applied.status_code == 200, applied.text
        body = applied.json()
        assert body["resolutionId"] == resolution_id
        assert body["decisionRunId"] == run_id
        assert body["autoValidation"]["status"] == "COMPLETED"

        detail = client.get(
            f"/api/change-reviews/sessions/{session_id}/decisions/{high_decision}",
            headers=_headers(account),
        ).json()
        assert detail["humanDecisions"][-1]["resolutionId"] == resolution_id

        after = client.get(
            f"/api/change-reviews/sessions/{session_id}/delivery-gate",
            headers=_headers(account),
        ).json()
        codes = {item["code"] for item in after["blockers"]}
        assert "CONFLICTS_NEEDS_HUMAN" not in codes
        assert "NEEDS_HUMAN_DECISIONS" in codes


def test_assigned_to_other_user_is_forbidden_and_admin_can_override():
    account = new_tenant("Review Assign")
    tenant_id = account["user"]["tenant_id"]
    db = tenant_db(tenant_id)
    try:
        data = scenario_normal(db, tenant_id)
    finally:
        db.close()
    assignee = _second_user(tenant_id)
    reviewer = _second_user(tenant_id)
    admin = _second_user(tenant_id, admin=True)

    with TestClient(app) as client:
        created = _assignment(
            client,
            account,
            data["session_id"],
            data["decision_id"],
            assignedUserId=assignee["user"]["id"],
        )
        assert created.status_code == 201, created.text
        assignment = created.json()
        # 指派给他人后，普通成员不能提交。
        assert _submit(client, reviewer, data["session_id"], assignment["id"]).status_code == 403
        # 被指派人可以提交。
        assert _submit(
            client, assignee, data["session_id"], assignment["id"], verdict="REJECT"
        ).status_code == 200

        # 管理员可越过指派（重新开审后由管理员提交）。
        second = _assignment(
            client,
            account,
            data["session_id"],
            data["decision_id"],
            assignedUserId=assignee["user"]["id"],
        )
        assert second.status_code == 201, second.text
        assert _submit(
            client, admin, data["session_id"], second.json()["id"], verdict="ACCEPT"
        ).status_code == 200


def test_cross_tenant_and_forged_ids_are_hidden():
    owner = new_tenant("Review Owner")
    outsider = new_tenant("Review Outsider")
    tenant_id = owner["user"]["tenant_id"]
    db = tenant_db(tenant_id)
    try:
        data = scenario_normal(db, tenant_id)
    finally:
        db.close()

    with TestClient(app) as client:
        assignment = _assignment(client, owner, data["session_id"], data["decision_id"]).json()
        assert client.get(
            f"/api/change-reviews/sessions/{data['session_id']}/human-reviews/{assignment['id']}",
            headers=_headers(outsider),
        ).status_code == 404
        assert client.post(
            f"/api/change-reviews/sessions/{data['session_id']}/human-reviews/{assignment['id']}/decisions",
            headers=_headers(outsider),
            json={"verdict": "ACCEPT", "reason": "x", "expectedVersion": 1},
        ).status_code == 404
        assert _assignment(
            client, owner, str(uuid.uuid4()), data["decision_id"]
        ).status_code == 404
        assert _assignment(
            client, owner, data["session_id"], str(uuid.uuid4())
        ).status_code == 404
        assert client.get(
            f"/api/change-reviews/sessions/{data['session_id']}/human-reviews/{uuid.uuid4()}",
            headers=_headers(owner),
        ).status_code == 404


def test_invalid_verdict_and_blank_reason_are_rejected():
    account = new_tenant("Review Validate")
    tenant_id = account["user"]["tenant_id"]
    db = tenant_db(tenant_id)
    try:
        data = scenario_normal(db, tenant_id)
    finally:
        db.close()

    with TestClient(app) as client:
        assignment = _assignment(client, account, data["session_id"], data["decision_id"]).json()
        bad_verdict = client.post(
            f"/api/change-reviews/sessions/{data['session_id']}/human-reviews/{assignment['id']}/decisions",
            headers=_headers(account),
            json={"verdict": "MAYBE", "reason": "x", "expectedVersion": 1},
        )
        assert bad_verdict.status_code == 400
        blank = client.post(
            f"/api/change-reviews/sessions/{data['session_id']}/human-reviews/{assignment['id']}/decisions",
            headers=_headers(account),
            json={"verdict": "ACCEPT", "reason": "   ", "expectedVersion": 1},
        )
        assert blank.status_code in (400, 422)


def test_list_filters_and_withdraw():
    account = new_tenant("Review List")
    tenant_id = account["user"]["tenant_id"]
    db = tenant_db(tenant_id)
    try:
        data = scenario_normal(db, tenant_id)
    finally:
        db.close()

    with TestClient(app) as client:
        assignment = _assignment(client, account, data["session_id"], data["decision_id"]).json()
        listing = client.get(
            f"/api/change-reviews/sessions/{data['session_id']}/human-reviews?status=PENDING",
            headers=_headers(account),
        ).json()
        assert [item["id"] for item in listing["items"]] == [assignment["id"]]
        assert listing["items"][0]["findingTitle"] == "Missing authorization"
        assert listing["items"][0]["decisionStage"] == "PROPOSED"

        withdrawn = client.post(
            f"/api/change-reviews/sessions/{data['session_id']}/human-reviews/{assignment['id']}/withdraw",
            headers=_headers(account),
            json={"expectedVersion": 1, "reason": "duplicate"},
        )
        assert withdrawn.status_code == 200, withdrawn.text
        assert withdrawn.json()["status"] == "WITHDRAWN"

        history = client.get(
            f"/api/change-reviews/sessions/{data['session_id']}/human-reviews/{assignment['id']}/history",
            headers=_headers(account),
        ).json()
        assert history["audit"][-1]["action"] == "assignment_withdrawn"

        # 终结后可重新开审
        assert _assignment(
            client, account, data["session_id"], data["decision_id"]
        ).status_code == 201
