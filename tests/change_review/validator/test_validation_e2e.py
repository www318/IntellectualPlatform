"""B3-05-09 E2E：Digest -> PROPOSED -> 冲突裁决 -> 人工 -> VALIDATED 全链路。

真实 PostgreSQL；含无冲突独立验证、冲突组等待、人工闭环后重验。
"""
from __future__ import annotations

import uuid

from testlib import register_account

from services.api import database
from services.change_review.conflict_resolution import human_review, resolver as cr
from services.change_review.reviewer.decision_persistence import create_decision
from services.change_review.validator import service
from services.change_review.validator.enums import FinalResult

DIFF = (
    "@@ -1,3 +1,3 @@\n def auth(user):\n"
    "-    query = f\"SELECT * FROM u WHERE id={user.id}\"\n"
    "+    query = f\"SELECT * FROM users WHERE id={user.id}\"\n"
    "     return db.run(query)\n"
)


def _account(tag: str):
    account = register_account(f"Validator E2E {tag}", email=f"ve2e-{tag}@example.test")
    tenant_id = account["user"]["tenant_id"]
    return tenant_id, database.connect(tenant_id)


def _seed_world(db, tenant_id: str) -> dict:
    digest_id, session_id, run_id = str(uuid.uuid4()), str(uuid.uuid4()), str(uuid.uuid4())
    db.execute(
        "INSERT INTO change_digests(id,tenant_id,branch,signature,digest) VALUES(?,?,?,?,?)",
        (
            digest_id, tenant_id, "feat/auth", f"sig-{uuid.uuid4().hex[:6]}",
            {"files": [{"path": "src/auth.py", "status": "modified", "diff": DIFF}]},
        ),
    )
    db.execute(
        "INSERT INTO change_review_sessions(id,tenant_id,digest_id,strategy,status) "
        "VALUES(?,?,?,'full','completed')",
        (session_id, tenant_id, digest_id),
    )
    db.execute(
        "INSERT INTO change_review_decision_runs(id,tenant_id,session_id,"
        "logical_execution_id,input_fingerprint,configuration_hash,"
        "context_snapshot,context_fingerprint) "
        "VALUES(?,?,?,?,?,?,'{}',?)",
        (run_id, tenant_id, session_id, f"l-{uuid.uuid4().hex[:8]}", "f", "c", "b" * 64),
    )
    return {"digestId": digest_id, "sessionId": session_id, "runId": run_id}


def _finding(db, tenant_id: str, session_id: str, *, severity: str = "HIGH",
             quote: str = "SELECT * FROM users WHERE id=", title: str = "SQL injection") -> str:
    fid = str(uuid.uuid4())
    db.execute(
        "INSERT INTO change_review_findings("
        "id,tenant_id,session_id,source_agent_id,finding_key,category,severity,"
        "title,description,file_path,start_line,end_line,quote,confidence,"
        "verification_status,reasoning,recommendation,status,evidence,raw_payload,version"
        ") VALUES(?,?,?,NULL,?, 'SECURITY',?,?, 'd', 'src/auth.py',2,2,?,0.9,"
        "'EVIDENCE_VALID','r','rec','validated',?, '{\"raw\": true}',1)",
        (fid, tenant_id, session_id, f"k-{uuid.uuid4().hex[:6]}", severity, title, quote, {}),
    )
    return fid


def _proposed(db, tenant_id: str, session_id: str, run_id: str, fid: str,
              verdict: str = "CONFIRMED", confidence: float = 0.9) -> str:
    return create_decision(
        db,
        tenant_id=tenant_id,
        session_id=session_id,
        decision_run_id=run_id,
        finding_id=fid,
        decision=verdict,
        confidence=confidence,
        reasoning_summary="evidence quote appears in diff",
    ).id


def test_e2e_valid_finding_to_validated():
    tenant_id, db = _account("happy")
    try:
        world = _seed_world(db, tenant_id)
        fid = _finding(db, tenant_id, world["sessionId"])
        _proposed(db, tenant_id, world["sessionId"], world["runId"], fid)
        db.commit()

        outcome = service.run_decision_validation(
            db, tenant_id, world["sessionId"], _decision_id(db, tenant_id, fid)
        )
        assert outcome["result"] == FinalResult.VALIDATED
        assert outcome["validatedDecisionId"]
        row = db.execute(
            "SELECT stage, decision FROM change_review_decisions "
            "WHERE tenant_id=? AND id=?",
            (tenant_id, outcome["validatedDecisionId"]),
        ).fetchone()
        assert row["stage"] == "VALIDATED" and row["decision"] == "CONFIRMED"
    finally:
        db.close()


def test_e2e_forged_quote_to_rejected():
    tenant_id, db = _account("forged")
    try:
        world = _seed_world(db, tenant_id)
        fid = _finding(
            db, tenant_id, world["sessionId"],
            quote="verify_user(token)",  # 伪造引文：不在 Diff
        )
        _proposed(db, tenant_id, world["sessionId"], world["runId"], fid)
        db.commit()
        outcome = service.run_decision_validation(
            db, tenant_id, world["sessionId"], _decision_id(db, tenant_id, fid)
        )
        assert outcome["result"] == FinalResult.REJECTED
        assert outcome["validatedDecisionId"] is None
    finally:
        db.close()


def test_e2e_conflict_waits_then_validates():
    """冲突组未裁决 -> NEEDS_HUMAN 等待；B3-04 裁决后重验 -> VALIDATED。"""
    tenant_id, db = _account("conflict")
    try:
        world = _seed_world(db, tenant_id)
        f1 = _finding(db, tenant_id, world["sessionId"], severity="HIGH")
        f2 = _finding(db, tenant_id, world["sessionId"], severity="LOW",
                      quote="SELECT * FROM users WHERE id=", title="SQL injection")
        d1 = _proposed(db, tenant_id, world["sessionId"], world["runId"], f1)
        _proposed(db, tenant_id, world["sessionId"], world["runId"], f2)
        # 冲突组：挂进 findings 但先不裁决。
        group_id = str(uuid.uuid4())
        db.execute(
            "INSERT INTO change_review_conflict_groups(id,tenant_id,session_id,conflict_type,status) "
            "VALUES(?,?,?,'DUPLICATE','open')",
            (group_id, tenant_id, world["sessionId"]),
        )
        for fid in (f1, f2):
            db.execute(
                "INSERT INTO change_review_conflict_members(id,tenant_id,conflict_group_id,finding_id,role) "
                "VALUES(?,?,?,?, 'member')",
                (str(uuid.uuid4()), tenant_id, group_id, fid),
            )
        db.commit()

        waiting = service.run_decision_validation(db, tenant_id, world["sessionId"], d1)
        assert waiting["result"] == FinalResult.NEEDS_HUMAN  # 等待冲突收敛

        # B3-04 裁决后重验。
        cr.resolve_session_conflicts(db, tenant_id, world["sessionId"], world["runId"])
        db.commit()
        done = service.run_decision_validation(db, tenant_id, world["sessionId"], d1)
        assert done["result"] == FinalResult.VALIDATED
    finally:
        db.close()


def test_e2e_human_override_then_revalidate():
    """人工 OVERRIDE 后重验：输入指纹变化 -> 新验证运行。"""
    tenant_id, db = _account("human")
    try:
        world = _seed_world(db, tenant_id)
        fid = _finding(db, tenant_id, world["sessionId"])
        d1 = _proposed(db, tenant_id, world["sessionId"], world["runId"], fid,
                       verdict="NEEDS_HUMAN", confidence=0.4)
        db.commit()
        first = service.run_decision_validation(db, tenant_id, world["sessionId"], d1)
        assert first["result"] == FinalResult.VALIDATED  # NEEDS_HUMAN 无冲突 -> 通过

        # 人工 OVERRIDE 追加历史（B3-01 通道，不改写 PROPOSED）。
        from services.change_review.reviewer.decision_persistence import append_human_decision

        human = append_human_decision(
            db,
            tenant_id=tenant_id,
            decision_id=d1,
            actor_user_id=str(uuid.uuid4()),
            action="OVERRIDE",
            new_decision="CONFIRMED",
            reason="verified in source",
        )
        assert human.action == "OVERRIDE"
        db.commit()
        again = service.run_decision_validation(db, tenant_id, world["sessionId"], d1)
        assert again["reused"] is False  # 人工动作 -> 新运行
        assert again["result"] == FinalResult.VALIDATED
    finally:
        db.close()


def test_e2e_session_batch_validation():
    """批量验证：独立 Finding 各自验证，计数正确。"""
    tenant_id, db = _account("batch")
    try:
        world = _seed_world(db, tenant_id)
        f1 = _finding(db, tenant_id, world["sessionId"], title="issue one")
        f2 = _finding(db, tenant_id, world["sessionId"], quote="verify_user(token)", title="issue two")
        _proposed(db, tenant_id, world["sessionId"], world["runId"], f1)
        _proposed(db, tenant_id, world["sessionId"], world["runId"], f2)
        db.commit()

        summary = service.run_session_validations(
            db, tenant_id, world["sessionId"], decision_run_id=world["runId"]
        )
        assert summary["total"] == 2
        assert summary["counts"][FinalResult.VALIDATED] == 1
        assert summary["counts"][FinalResult.REJECTED] == 1
    finally:
        db.close()


def _decision_id(db, tenant_id: str, finding_id: str) -> str:
    return str(db.execute(
        "SELECT id FROM change_review_decisions WHERE tenant_id=? AND finding_id=? AND stage='PROPOSED'",
        (tenant_id, finding_id),
    ).fetchone()["id"])
