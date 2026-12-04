"""B3-05-06/07：持久化、幂等、并发、事务、RLS 测试（真实 PostgreSQL）。

含攻击场景六（并发验证）：20 并发 -> 1 条 VALIDATED、0 重复计费、0 覆盖。
"""
from __future__ import annotations

import threading
import uuid

from testlib import register_account, runtime_connection

from services.api import database
from services.change_review.validator import persistence, service
from services.change_review.validator.enums import ExecutionStatus, FinalResult
from services.change_review.validator.models import ValidationInput

FP = "a" * 64


def _account(tag: str):
    account = register_account(f"Validator {tag}", email=f"val-{tag}@example.test")
    tenant_id = account["user"]["tenant_id"]
    return tenant_id, database.connect(tenant_id)


def _seed(
    db,
    tenant_id: str,
    *,
    quote: str = "SELECT * FROM users WHERE id=",
    diff_quote: str | None = None,
) -> tuple[str, str]:
    """digest（真实 diff）-> session -> run -> finding -> PROPOSED decision。

    ``diff_quote`` 与 ``quote`` 分离可构造「引文不在 Diff」的攻击样本。
    """
    digest_id, session_id, run_id = str(uuid.uuid4()), str(uuid.uuid4()), str(uuid.uuid4())
    diff = (
        "@@ -1,3 +1,3 @@\n def auth(user):\n"
        f"-    old()\n+    {diff_quote or quote}\n     return 1\n"
    )
    db.execute(
        "INSERT INTO change_digests(id,tenant_id,branch,signature,digest) VALUES(?,?,?,?,?)",
        (digest_id, tenant_id, "feat/x", f"sig-{uuid.uuid4().hex[:6]}", {"files": [{"path": "src/auth.py", "diff": diff}]}),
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
        (run_id, tenant_id, session_id, f"l-{uuid.uuid4().hex[:8]}", "f", "c", FP),
    )
    finding_id = str(uuid.uuid4())
    db.execute(
        "INSERT INTO change_review_findings("
        "id,tenant_id,session_id,source_agent_id,finding_key,category,severity,"
        "title,description,file_path,start_line,end_line,quote,confidence,"
        "verification_status,reasoning,recommendation,status,evidence,raw_payload,version"
        ") VALUES(?,?,?,NULL,'k1','SECURITY','HIGH','SQL injection','d',"
        "'src/auth.py',2,2,?,0.9,'EVIDENCE_VALID','r','rec','validated',?, '{\"raw\": true}',1)",
        (finding_id, tenant_id, session_id, quote, {}),
    )
    decision_id = str(uuid.uuid4())
    db.execute(
        "INSERT INTO change_review_decisions("
        "id,tenant_id,session_id,decision_run_id,finding_id,decision,"
        "confidence,reasoning_summary,stage"
        ") VALUES(?,?,?,?,?, 'CONFIRMED', 0.9, 'real evidence', 'PROPOSED')",
        (decision_id, tenant_id, session_id, run_id, finding_id),
    )
    return session_id, decision_id


def _claim_only(db, tenant_id: str, session_id: str, decision_id: str) -> dict:
    rid = ValidationInput(
        tenant_id=tenant_id, session_id=session_id,
        decision_run_id=_run_id_of(db, tenant_id, decision_id),
        finding_id=_finding_id_of(db, tenant_id, decision_id),
        decision_id=decision_id, context_fingerprint=FP,
    )
    return persistence.claim_validation_run(db, rid)


def _run_id_of(db, tenant_id: str, decision_id: str) -> str:
    return str(db.execute(
        "SELECT decision_run_id FROM change_review_decisions WHERE tenant_id=? AND id=?",
        (tenant_id, decision_id),
    ).fetchone()["decision_run_id"])


def _finding_id_of(db, tenant_id: str, decision_id: str) -> str:
    return str(db.execute(
        "SELECT finding_id FROM change_review_decisions WHERE tenant_id=? AND id=?",
        (tenant_id, decision_id),
    ).fetchone()["finding_id"])


# --- 幂等（§9.1） ------------------------------------------------------------

def test_same_input_reuses_result_without_second_validated():
    tenant_id, db = _account("idem")
    try:
        session_id, decision_id = _seed(db, tenant_id)
        db.commit()
        first = service.run_decision_validation(db, tenant_id, session_id, decision_id)
        second = service.run_decision_validation(db, tenant_id, session_id, decision_id)
        assert first["result"] == FinalResult.VALIDATED
        assert second["reused"] and second["result"] == FinalResult.VALIDATED
        count = db.execute(
            "SELECT COUNT(*) FROM change_review_decisions WHERE tenant_id=? AND stage='VALIDATED'",
            (tenant_id,),
        ).fetchone()
        assert count["count"] == 1  # 不重复写 VALIDATED
    finally:
        db.close()


def test_input_fingerprint_change_creates_new_run():
    """人工追加动作 -> human_decision_id 变化 -> 新验证运行，旧行保留。"""
    tenant_id, db = _account("fingerprint")
    try:
        session_id, decision_id = _seed(db, tenant_id)
        db.commit()
        service.run_decision_validation(db, tenant_id, session_id, decision_id)
        # 人工动作追加后重验。
        db.execute(
            "INSERT INTO change_review_human_decisions("
            "id,tenant_id,decision_id,actor_user_id,action,previous_decision,new_decision,reason"
            ") VALUES(?,?,?,?, 'CONFIRM','CONFIRMED','CONFIRMED','confirmed')",
            (str(uuid.uuid4()), tenant_id, decision_id, str(uuid.uuid4())),
        )
        db.commit()
        again = service.run_decision_validation(db, tenant_id, session_id, decision_id)
        assert again["reused"] is False  # 新运行
        runs = db.execute(
            "SELECT COUNT(*) FROM change_review_validation_runs WHERE tenant_id=?",
            (tenant_id,),
        ).fetchone()
        assert runs["count"] == 2  # 旧记录保留
    finally:
        db.close()


def test_same_key_different_input_rejected():
    tenant_id, db = _account("conflict")
    try:
        session_id, decision_id = _seed(db, tenant_id)
        db.commit()
        run = _claim_only(db, tenant_id, session_id, decision_id)
        db.commit()
        # 同 decision 构造不同指纹的输入 -> 同 request_hash（键含指纹，故不同键）；
        # 防御路径：直接篡改存储指纹后同键重放 -> IdempotencyConflict。
        rid = ValidationInput(
            tenant_id=tenant_id, session_id=session_id,
            decision_run_id=run["decisionRunId"], finding_id=_finding_id_of(db, tenant_id, decision_id),
            decision_id=decision_id, context_fingerprint=FP,
        )
        db.execute(
            "UPDATE change_review_validation_runs SET input_fingerprint='tampered' "
            "WHERE tenant_id=? AND id=?",
            (tenant_id, run["id"]),
        )
        db.commit()
        import pytest

        from services.change_review.validator.exceptions import IdempotencyConflict

        with pytest.raises(IdempotencyConflict):
            persistence.claim_validation_run(db, rid)
    finally:
        db.close()


# --- 并发（攻击场景六） ------------------------------------------------------

def test_attack_concurrent_validation_single_validated():
    tenant_id, db = _account("concurrent")
    try:
        session_id, decision_id = _seed(db, tenant_id)
        db.commit()
        results = []
        errors = []

        def _worker():
            try:
                conn = database.connect(tenant_id)
                try:
                    outcome = service.run_decision_validation(conn, tenant_id, session_id, decision_id)
                    results.append(outcome)
                finally:
                    conn.close()
            except Exception as error:  # noqa: BLE001
                errors.append(error)

        threads = [threading.Thread(target=_worker) for _ in range(20)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()

        validated = db.execute(
            "SELECT COUNT(*) FROM change_review_decisions WHERE tenant_id=? AND stage='VALIDATED'",
            (tenant_id,),
        ).fetchone()
        runs = db.execute(
            "SELECT COUNT(*) FROM change_review_validation_runs WHERE tenant_id=?",
            (tenant_id,),
        ).fetchone()
        assert validated["count"] == 1  # 有效 VALIDATED 记录：1
        assert runs["count"] == 1       # 无重复运行记录（历史覆盖：0）
        succeeded = [r for r in results if r.get("result") == FinalResult.VALIDATED]
        assert succeeded  # 至少一个成功
    finally:
        db.close()


# --- 状态机与失败语义（§9.2） ------------------------------------------------

def test_failed_run_keeps_record_and_allows_retry():
    tenant_id, db = _account("retry")
    try:
        session_id, decision_id = _seed(db, tenant_id)
        db.commit()
        run = _claim_only(db, tenant_id, session_id, decision_id)
        db.commit()
        persistence.save_checks(
            db, tenant_id, run["id"],
            [],  # 无检查
        )
        persistence.finish_validation_run(
            db, tenant_id, run["id"], status=ExecutionStatus.FAILED, error="db timeout"
        )
        db.commit()
        history = persistence.load_validation_history(db, tenant_id, decision_id)
        assert history[0]["status"] == ExecutionStatus.FAILED
        assert history[0]["error"] == "db timeout"
        # FAILED 不占幂等键：重试可新建运行。
        retry = _claim_only(db, tenant_id, session_id, decision_id)
        assert retry["reused"] is False
        history = persistence.load_validation_history(db, tenant_id, decision_id)
        assert len(history) == 2  # 原执行记录保留
    finally:
        db.close()


def test_rejected_run_produces_no_validated():
    tenant_id, db = _account("reject")
    try:
        session_id, decision_id = _seed(
            db, tenant_id, quote="nonexistent_quote()", diff_quote="real code line()"
        )
        db.commit()
        outcome = service.run_decision_validation(db, tenant_id, session_id, decision_id)
        assert outcome["result"] == FinalResult.REJECTED
        validated = db.execute(
            "SELECT COUNT(*) FROM change_review_decisions WHERE tenant_id=? AND stage='VALIDATED'",
            (tenant_id,),
        ).fetchone()
        assert validated["count"] == 0  # REJECTED 不允许产生 VALIDATED
    finally:
        db.close()


# --- RLS（租户隔离） ---------------------------------------------------------

def test_rls_isolates_validation_runs():
    tenant_id, db = _account("rls")
    try:
        session_id, decision_id = _seed(db, tenant_id)
        db.commit()
        service.run_decision_validation(db, tenant_id, session_id, decision_id)
        db.commit()
        with runtime_connection() as runtime:
            runtime.execute(
                "SELECT set_config('app.tenant_id', %s::text, false)", (str(tenant_id),)
            )
            runtime.commit()
            row = runtime.execute(
                "SELECT COUNT(*) FROM change_review_validation_runs"
            ).fetchone()
            assert row[0] == 1
            row = runtime.execute(
                "SELECT COUNT(*) FROM change_review_validation_checks"
            ).fetchone()
            assert row[0] > 0
            runtime.execute("SELECT set_config('app.tenant_id', %s::text, false)", ("",))
            runtime.commit()
            assert runtime.execute(
                "SELECT COUNT(*) FROM change_review_validation_runs"
            ).fetchone()[0] == 0
    finally:
        db.close()


# --- PROPOSED 零触碰 + 追加式历史 --------------------------------------------

def test_proposed_row_never_modified_validated_appended():
    tenant_id, db = _account("append")
    try:
        session_id, decision_id = _seed(db, tenant_id)
        db.commit()
        before = db.execute(
            "SELECT stage, decision, confidence, reasoning_summary "
            "FROM change_review_decisions WHERE tenant_id=? AND id=?",
            (tenant_id, decision_id),
        ).fetchone()
        service.run_decision_validation(db, tenant_id, session_id, decision_id)
        db.commit()
        after = db.execute(
            "SELECT stage, decision, confidence, reasoning_summary "
            "FROM change_review_decisions WHERE tenant_id=? AND id=?",
            (tenant_id, decision_id),
        ).fetchone()
        assert dict(before) == dict(after)
        assert after["stage"] == "PROPOSED"  # 原行未被改写
        validated_row = db.execute(
            "SELECT * FROM change_review_decisions "
            "WHERE tenant_id=? AND stage='VALIDATED'",
            (tenant_id,),
        ).fetchone()
        assert validated_row is not None
        assert str(validated_row["finding_id"]) == _finding_id_of(db, tenant_id, decision_id)
        assert validated_row["root_cause"].startswith("validated:")
    finally:
        db.close()


def test_checks_persisted_with_failure_codes():
    tenant_id, db = _account("checks")
    try:
        session_id, decision_id = _seed(
            db, tenant_id, quote="nonexistent_quote()", diff_quote="real code line()"
        )
        db.commit()
        outcome = service.run_decision_validation(db, tenant_id, session_id, decision_id)
        checks = persistence.load_validation_checks(db, tenant_id, outcome["validationRunId"])
        assert checks
        failures = [c for c in checks if c["status"] == "FAIL"]
        assert failures
        assert failures[0]["failureCode"]  # 失败必有失败码
        codes = {c["checkCode"] for c in checks}
        assert "QUOTE_LOCATED" in codes
    finally:
        db.close()


def test_validation_history_is_append_only():
    tenant_id, db = _account("history")
    try:
        session_id, decision_id = _seed(db, tenant_id)
        db.commit()
        service.run_decision_validation(db, tenant_id, session_id, decision_id)
        db.execute(
            "INSERT INTO change_review_human_decisions("
            "id,tenant_id,decision_id,actor_user_id,action,previous_decision,new_decision,reason"
            ") VALUES(?,?,?,?, 'CONFIRM','CONFIRMED','CONFIRMED','ok')",
            (str(uuid.uuid4()), tenant_id, decision_id, str(uuid.uuid4())),
        )
        db.commit()
        service.run_decision_validation(db, tenant_id, session_id, decision_id)
        history = persistence.load_validation_history(db, tenant_id, decision_id)
        assert len(history) == 2
        assert all(item["checks"] for item in history)
    finally:
        db.close()
