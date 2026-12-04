"""B3-03-04/05/06：引擎、Decision Run 集成、幂等、用量与成本（真实 PostgreSQL）。

Mock Client 注入沿用 change_review 既有 client_factory 模式；
真实 Model Profile 冒烟见 test_reviewer_e2e.py。
"""
from __future__ import annotations

import json
import uuid

import pytest
from testlib import register_account, runtime_connection

from services.api import database
from services.change_review.reviewer import execution_service, persistence
from services.change_review.reviewer.exceptions import (
    ExecutionConflict,
    ReviewerCallError,
    ReviewerInputError,
    ResponseParseError,
    ResponseSchemaError,
)
from services.change_review.reviewer.llm_models import (
    REVIEWER_OUTPUT_SCHEMA_VERSION,
    ReviewerInput,
    evidence_ref_id,
)
from services.change_review.reviewer.reviewer_engine import execute_reviewer
from services.model_gateway.client import ChatResult

FP = "c" * 64


class FakeClient:
    model = "fake-reviewer-model"
    provider = "fake"

    def __init__(self, text: str, *, finish_reason: str = "stop", usage: dict | None = None):
        self.text = text
        self.finish_reason = finish_reason
        self.usage = usage or {}
        self.calls = 0

    def complete(self, messages, *, temperature=None, max_tokens=None):
        self.calls += 1
        return ChatResult(
            text=self.text,
            model=self.model,
            finish_reason=self.finish_reason,
            prompt_tokens=self.usage.get("prompt_tokens", 120),
            completion_tokens=self.usage.get("completion_tokens", 60),
            cached_input_tokens=self.usage.get("cached_input_tokens", 10),
            reasoning_tokens=self.usage.get("reasoning_tokens", 5),
            latency_ms=9,
        )


def _account(tag: str):
    account = register_account(f"Reviewer LLM {tag}", email=f"llm-{tag}@example.test")
    tenant_id = account["user"]["tenant_id"]
    return tenant_id, database.connect(tenant_id)


def _seed(db, tenant_id: str, *, findings: int = 1) -> tuple[str, str, dict]:
    """digest -> session -> run(含冻结快照)，返回 (session_id, run_id, snapshot)。"""
    digest_id, session_id = str(uuid.uuid4()), str(uuid.uuid4())
    db.execute(
        "INSERT INTO change_digests(id,tenant_id,branch,signature,digest) VALUES(?,?,?,?,?)",
        (digest_id, tenant_id, "feat/x", f"sig-{uuid.uuid4().hex[:6]}", {"files": []}),
    )
    db.execute(
        "INSERT INTO change_review_sessions(id,tenant_id,digest_id,strategy,status) "
        "VALUES(?,?,?,'full','completed')",
        (session_id, tenant_id, digest_id),
    )
    finding_ids = []
    for i in range(findings):
        fid = str(uuid.uuid4())
        finding_ids.append(fid)
        db.execute(
            "INSERT INTO change_review_findings("
            "id,tenant_id,session_id,source_agent_id,finding_key,category,severity,"
            "title,description,file_path,start_line,end_line,quote,confidence,"
            "verification_status,reasoning,recommendation,status,evidence,raw_payload,version"
            ") VALUES(?,?,?,NULL,?, 'SECURITY','HIGH',?, 'd','src/a.py',1,1,'bad()',0.9,"
            "'EVIDENCE_VALID','r','rec','validated',?, '{\"raw\": true}',1)",
            (fid, tenant_id, session_id, f"k{i}", f"issue {i}", {}),
        )
    snapshot = {
        "sessionId": session_id,
        "decisionRunId": "pending",
        "digestId": digest_id,
        "findings": [
            {
                "findingId": fid,
                "findingKey": f"k{i}",
                "category": "SECURITY",
                "severity": "HIGH",
                "title": f"issue {i}",
                "description": "d",
                "filePath": "src/a.py",
                "startLine": 1,
                "endLine": 1,
                "quote": "bad()",
                "evidence": [{"filePath": "src/a.py", "quote": "bad()", "sourceStatus": "VALID"}],
                "conflictGroupIds": [],
            }
            for i, fid in enumerate(finding_ids)
        ],
        "conflicts": [],
        "agents": [],
        "diffExcerpts": [],
        "omittedFindings": [],
    }
    run_id = str(uuid.uuid4())
    db.execute(
        "INSERT INTO change_review_decision_runs(id,tenant_id,session_id,"
        "logical_execution_id,input_fingerprint,configuration_hash,"
        "context_snapshot,context_fingerprint) "
        "VALUES(?,?,?,?,?,?,?,?)",
        (
            run_id, tenant_id, session_id,
            f"lid-{uuid.uuid4().hex[:8]}", "f1", "c1",
            snapshot, FP,
        ),
    )
    snapshot["decisionRunId"] = run_id
    return session_id, run_id, snapshot


def _valid_output(snapshot: dict) -> str:
    decisions = [
        {
            "finding_id": item["findingId"],
            "verdict": "CONFIRMED",
            "confidence": 0.88,
            "rationale": "evidence quote appears in diff",
            "evidence_ids": [evidence_ref_id(item["findingId"], 0)],
            "conflict_group_ids": [],
            "missing_evidence": [],
        }
        for item in snapshot["findings"]
    ]
    return json.dumps(
        {
            "schema_version": REVIEWER_OUTPUT_SCHEMA_VERSION,
            "context_fingerprint": FP,
            "overall_assessment": "findings look real",
            "decisions": decisions,
            "unresolved_questions": [],
            "summary": "all reviewed",
        }
    )


def _reviewer_input(snapshot: dict) -> ReviewerInput:
    return ReviewerInput(
        decision_run_id=snapshot["decisionRunId"],
        session_id=snapshot["sessionId"],
        context_fingerprint=FP,
        context_snapshot=snapshot,
    )


# --- 引擎（只读、Mock） ------------------------------------------------------


def test_engine_rejects_empty_context():
    with pytest.raises(ReviewerInputError):
        execute_reviewer(
            ReviewerInput(
                decision_run_id="r", session_id="s",
                context_fingerprint=FP, context_snapshot={},
            ),
            lambda: FakeClient("{}"),
        )


def test_engine_rejects_bad_fingerprint():
    with pytest.raises(ReviewerInputError):
        execute_reviewer(
            ReviewerInput(
                decision_run_id="r", session_id="s",
                context_fingerprint="short", context_snapshot={"findings": [{"findingId": "f"}]},
            ),
            lambda: FakeClient("{}"),
        )


def test_engine_requires_model_client():
    snapshot = {"decisionRunId": "r1", "sessionId": "s1", "findings": [{"findingId": "f0", "evidence": []}]}
    rid = ReviewerInput(
        decision_run_id="r1", session_id="s1", context_fingerprint=FP, context_snapshot=snapshot
    )
    with pytest.raises(ReviewerCallError):
        execute_reviewer(rid, lambda: None)


def test_engine_truncated_output_is_explicit_failure():
    snapshot = {"decisionRunId": "r1", "sessionId": "s1", "findings": [{"findingId": "f0", "evidence": []}]}
    rid = ReviewerInput(
        decision_run_id="r1", session_id="s1", context_fingerprint=FP, context_snapshot=snapshot
    )
    with pytest.raises(ReviewerCallError, match="截断"):
        execute_reviewer(rid, lambda: FakeClient('{"partial":', finish_reason="length"))


def test_engine_success_returns_output_and_call_record():
    tenant_id, db = _account("engine")
    try:
        _, _, snapshot = _seed(db, tenant_id)
        db.commit()
        output, call = execute_reviewer(_reviewer_input(snapshot), lambda: FakeClient(_valid_output(snapshot)))
        assert output.decisions and output.decisions[0].verdict == "CONFIRMED"
        assert call.model == "fake-reviewer-model"
        assert call.prompt_tokens == 120 and call.cached_input_tokens == 10
    finally:
        db.close()


# --- Decision Run 集成 / 幂等 -------------------------------------------------


def test_execution_end_to_end_persists_proposed_decisions():
    tenant_id, db = _account("e2e")
    try:
        session_id, run_id, snapshot = _seed(db, tenant_id, findings=2)
        db.commit()
        result = execution_service.run_reviewer_execution(
            db, tenant_id, run_id, lambda: FakeClient(_valid_output(snapshot))
        )
        assert result["status"] == "SUCCEEDED" and not result["reused"]
        proposals = persistence.get_proposed_decisions(db, tenant_id, run_id)
        assert len(proposals) == 2
        assert all(item["verdict"] == "CONFIRMED" for item in proposals)
        # 建议是 PROPOSED，不是最终裁决。
        row = db.execute(
            "SELECT stage, reviewer_execution_id FROM change_review_decisions "
            "WHERE tenant_id=? AND decision_run_id=?",
            (tenant_id, run_id),
        ).fetchone()
        assert row["stage"] == "PROPOSED" and row["reviewer_execution_id"]
    finally:
        db.close()


def test_same_input_reuses_execution_without_second_model_call():
    tenant_id, db = _account("idem")
    try:
        _, run_id, snapshot = _seed(db, tenant_id)
        db.commit()
        client = FakeClient(_valid_output(snapshot))
        first = execution_service.run_reviewer_execution(db, tenant_id, run_id, lambda: client)
        second = execution_service.run_reviewer_execution(db, tenant_id, run_id, lambda: client)
        assert first["status"] == "SUCCEEDED"
        assert second["status"] == "SUCCEEDED" and second["reused"]
        assert client.calls == 1  # 第二次没有再调模型、不重复计费
    finally:
        db.close()


def test_same_run_different_input_is_rejected():
    tenant_id, db = _account("conflict")
    try:
        _, run_id, snapshot = _seed(db, tenant_id)
        db.commit()
        execution_service.run_reviewer_execution(db, tenant_id, run_id, lambda: FakeClient(_valid_output(snapshot)))
        # 同 Decision Run 换 Prompt 版本：拒绝，不静默复用旧结果。
        with pytest.raises(ExecutionConflict):
            execution_service.run_reviewer_execution(
                db, tenant_id, run_id,
                lambda: FakeClient(_valid_output(snapshot)),
                prompt_version="reviewer-prompt-v2",
            )
    finally:
        db.close()


def test_model_failure_saves_failure_state_and_unknown_cost():
    tenant_id, db = _account("fail")
    try:
        _, run_id, snapshot = _seed(db, tenant_id)
        db.commit()

        def _boom():
            raise RuntimeError("model gateway request failed: timeout")

        class _RaisingClient:
            model = "fake"
            provider = "fake"

            def complete(self, messages, *, temperature=None, max_tokens=None):
                raise RuntimeError("model gateway request failed: timeout")

        result = execution_service.run_reviewer_execution(db, tenant_id, run_id, lambda: _RaisingClient())
        assert result["status"] == "TIMEOUT"
        row = db.execute(
            "SELECT status, error FROM change_review_reviewer_executions "
            "WHERE tenant_id=? AND decision_run_id=?",
            (tenant_id, run_id),
        ).fetchone()
        assert row["status"] == "TIMEOUT" and "timeout" in row["error"]
        usage = db.execute(
            "SELECT status, cost_status FROM model_usage WHERE tenant_id=? AND purpose='reviewer'",
            (tenant_id,),
        ).fetchone()
        # 无真实 Usage：不虚构 Token，不记零成本。
        assert usage["status"] == "error"
        assert usage["cost_status"] == "unknown"
    finally:
        db.close()


def test_parse_failure_keeps_raw_for_audit_but_no_proposals():
    tenant_id, db = _account("parse")
    try:
        _, run_id, snapshot = _seed(db, tenant_id)
        db.commit()
        result = execution_service.run_reviewer_execution(
            db, tenant_id, run_id, lambda: FakeClient("this is not json")
        )
        assert result["status"] == "PARSE_FAILED"
        row = db.execute(
            "SELECT status, raw_response FROM change_review_reviewer_executions "
            "WHERE tenant_id=? AND decision_run_id=?",
            (tenant_id, run_id),
        ).fetchone()
        assert row["status"] == "PARSE_FAILED"
        assert row["raw_response"] == "this is not json"  # 原始响应留痕
        proposals = persistence.get_proposed_decisions(db, tenant_id, run_id)
        assert proposals == []  # 非法输出拒绝持久化建议
    finally:
        db.close()


def test_invalid_output_is_invalid_output_state():
    tenant_id, db = _account("invalid")
    try:
        _, run_id, snapshot = _seed(db, tenant_id)
        db.commit()
        payload = json.loads(_valid_output(snapshot))
        payload["decisions"][0]["verdict"] = "SUPER_VERDICT"
        result = execution_service.run_reviewer_execution(
            db, tenant_id, run_id, lambda: FakeClient(json.dumps(payload))
        )
        assert result["status"] == "INVALID_OUTPUT"
    finally:
        db.close()


def test_recovery_from_responded_does_not_recall_model():
    tenant_id, db = _account("recover")
    try:
        _, run_id, snapshot = _seed(db, tenant_id)
        db.commit()
        client = FakeClient(_valid_output(snapshot))
        execution_service.run_reviewer_execution(db, tenant_id, run_id, lambda: client)
        # 手工把执行行退回 RESPONDED 模拟 Tx B2 失败后的恢复现场。
        db.execute(
            "UPDATE change_review_reviewer_executions SET status='RESPONDED' "
            "WHERE tenant_id=? AND decision_run_id=?",
            (tenant_id, run_id),
        )
        db.commit()
        calls_before = client.calls
        result = execution_service.run_reviewer_execution(db, tenant_id, run_id, lambda: client)
        assert result["status"] == "SUCCEEDED" and result["recovered"]
        assert client.calls == calls_before  # 恢复路径不重新调模型
    finally:
        db.close()


def test_concurrent_execution_is_rejected():
    tenant_id, db = _account("concurrent")
    try:
        _, run_id, snapshot = _seed(db, tenant_id)
        db.commit()
        rid = _reviewer_input(snapshot)
        persistence.claim_execution(db, rid, tenant_id=tenant_id)
        db.commit()
        with pytest.raises(ExecutionConflict):
            persistence.claim_execution(db, rid, tenant_id=tenant_id)
    finally:
        db.close()


# --- 用量与成本 --------------------------------------------------------------


def test_usage_and_cost_ledger_attribution():
    tenant_id, db = _account("cost")
    try:
        _, run_id, snapshot = _seed(db, tenant_id)
        # 价格版本：确保 cost_entries 生成。
        db.execute(
            "INSERT INTO model_prices(id,tenant_id,provider,model,price_version,"
            "input_price_per_million,output_price_per_million,"
            "cached_input_price_per_million,cache_write_price_per_million) "
            "VALUES(?,?,?,?,1,1.0,2.0,0.5,0.2)",
            (str(uuid.uuid4()), tenant_id, "fake", "fake-reviewer-model"),
        )
        db.commit()
        execution_service.run_reviewer_execution(db, tenant_id, run_id, lambda: FakeClient(_valid_output(snapshot)))
        usage = db.execute(
            "SELECT * FROM model_usage WHERE tenant_id=? AND purpose='reviewer'",
            (tenant_id,),
        ).fetchone()
        assert usage["prompt_tokens"] == 120
        assert usage["completion_tokens"] == 60
        assert usage["cached_input_tokens"] == 10
        assert usage["reasoning_tokens"] == 5
        assert usage["step_id"] == run_id  # decision_run_id 归因
        assert usage["cost_status"] == "priced"
        assert float(usage["cost_usd"]) > 0
        # 成本明细按价格版本拆分：input(未缓存 110) + cached(10) + output(60)。
        rows = db.execute(
            "SELECT cost_type, quantity, amount FROM cost_entries WHERE tenant_id=?",
            (tenant_id,),
        ).fetchall()
        by_type = {row["cost_type"]: (float(row["quantity"]), float(row["amount"])) for row in rows}
        assert by_type["input_tokens"][0] == 110
        assert by_type["cached_input_tokens"][0] == 10
        assert by_type["output_tokens"][0] == 60
        # reasoning token 在 completion 内计价，不单独成条目（不重复计费）。
        assert "reasoning_tokens" not in by_type
    finally:
        db.close()


def test_missing_price_stays_unpriced_but_recorded():
    tenant_id, db = _account("unpriced")
    try:
        _, run_id, snapshot = _seed(db, tenant_id)
        db.commit()
        execution_service.run_reviewer_execution(db, tenant_id, run_id, lambda: FakeClient(_valid_output(snapshot)))
        usage = db.execute(
            "SELECT * FROM model_usage WHERE tenant_id=? AND purpose='reviewer'",
            (tenant_id,),
        ).fetchone()
        assert usage["prompt_tokens"] == 120  # 用量事实保留
        assert usage["cost_status"] == "unpriced"  # 成本未知，不阻塞
    finally:
        db.close()


def test_rls_isolates_reviewer_executions():
    tenant_id, db = _account("rls")
    try:
        _, run_id, snapshot = _seed(db, tenant_id)
        db.commit()
        execution_service.run_reviewer_execution(db, tenant_id, run_id, lambda: FakeClient(_valid_output(snapshot)))
        db.commit()
        with runtime_connection() as runtime:
            runtime.execute(
                "SELECT set_config('app.tenant_id', %s::text, false)", (str(tenant_id),)
            )
            runtime.commit()
            row = runtime.execute(
                "SELECT COUNT(*) FROM change_review_reviewer_executions"
            ).fetchone()
            assert row[0] == 1
            runtime.execute("SELECT set_config('app.tenant_id', %s::text, false)", ("",))
            runtime.commit()
            row = runtime.execute(
                "SELECT COUNT(*) FROM change_review_reviewer_executions"
            ).fetchone()
            assert row[0] == 0
    finally:
        db.close()


def test_schema_contract_migration_consistency():
    from pathlib import Path

    root = Path(__file__).resolve().parents[3]
    py_migration = root / "deployments/postgres/migrations/V110__reviewer_llm_executions.sql"
    java_migration = (
        root / "services/identity-java/src/main/resources/db/migration/V110__reviewer_llm_executions.sql"
    )
    assert py_migration.exists() and java_migration.exists()
    assert py_migration.read_text(encoding="utf-8") == java_migration.read_text(encoding="utf-8")
