"""B3-01：Reviewer 决策数据模型与持久化（真实 PostgreSQL）。

覆盖：Decision Run 创建与幂等、同一 Finding 多次裁决、历史保留、Evidence 外键、
Human Decision 追加、Tenant RLS、跨 Session/跨 Tenant 引用拒绝、事务回滚、
空库迁移、Python/Java 迁移一致性。
"""
from __future__ import annotations

import uuid

import psycopg
import pytest
from testlib import register_account, runtime_connection

from services.api import database
from services.change_review.reviewer import decision_persistence as dp
from services.change_review.reviewer.models import ReviewerEvidence


def _seed(db, tenant_id: str, *, session_tag: str = "s"):
    """铺一条 digest → session → finding 链路，返回 (session_id, finding_id)。"""
    digest_id, session_id, finding_id = (str(uuid.uuid4()) for _ in range(3))
    db.execute(
        "INSERT INTO change_digests(id,tenant_id,branch,signature) VALUES(?,?,?,?)",
        (digest_id, tenant_id, "feat/x", f"sig-{session_tag}"),
    )
    db.execute(
        "INSERT INTO change_review_sessions(id,tenant_id,digest_id,strategy,status) "
        "VALUES(?,?,?,'full','completed')",
        (session_id, tenant_id, digest_id),
    )
    db.execute(
        "INSERT INTO change_review_findings(id,tenant_id,session_id,category,severity,title) "
        "VALUES(?,?,?,'SECURITY','HIGH',?)",
        (finding_id, tenant_id, session_id, f"Missing tenant check {session_tag}"),
    )
    return session_id, finding_id


def _account(tag: str):
    account = register_account(f"Decision Tenant {tag}", email=f"decision-{tag}@example.test")
    tenant_id = account["user"]["tenant_id"]
    return tenant_id, account["user"]["id"], database.connect(tenant_id)


def test_decision_run_creation_and_idempotency():
    tenant_id, user_id, db = _account("run")
    try:
        session_id, _ = _seed(db, tenant_id)
        run, created = dp.create_decision_run(
            db, tenant_id=tenant_id, session_id=session_id,
            input_fingerprint="fp-1", configuration_hash="cfg-1",
            reviewer_agent_version_id=str(uuid.uuid4()),
            execution_run_id=str(uuid.uuid4()),
        )
        assert created and run.status == "QUEUED"
        assert run.logical_execution_id

        # 相同输入 + 相同配置 → 幂等复用，不新建 Run。
        again, created2 = dp.create_decision_run(
            db, tenant_id=tenant_id, session_id=session_id,
            input_fingerprint="fp-1", configuration_hash="cfg-1",
        )
        assert not created2 and again.id == run.id

        # 输入变化 → 新建 Run。
        other, created3 = dp.create_decision_run(
            db, tenant_id=tenant_id, session_id=session_id,
            input_fingerprint="fp-2", configuration_hash="cfg-1",
        )
        assert created3 and other.id != run.id

        # 配置变化 → 新建 Run。
        third, created4 = dp.create_decision_run(
            db, tenant_id=tenant_id, session_id=session_id,
            input_fingerprint="fp-1", configuration_hash="cfg-2",
        )
        assert created4 and third.id != run.id

        fetched = dp.get_decision_run(db, tenant_id, run.id)
        assert fetched and fetched.id == run.id
    finally:
        db.close()


def test_same_finding_multiple_decisions_keep_history():
    tenant_id, _, db = _account("multi")
    try:
        session_id, finding_id = _seed(db, tenant_id)
        run, _ = dp.create_decision_run(
            db, tenant_id=tenant_id, session_id=session_id,
            input_fingerprint="fp", configuration_hash="cfg",
        )
        first = dp.create_decision(
            db, tenant_id=tenant_id, session_id=session_id,
            decision_run_id=run.id, finding_id=finding_id,
            decision="REJECTED", reasoning_summary="证据不足",
        )
        second = dp.create_decision(
            db, tenant_id=tenant_id, session_id=session_id,
            decision_run_id=run.id, finding_id=finding_id,
            decision="CONFIRMED", severity="HIGH", confidence=0.9,
            reasoning_summary="补充证据后确认",
        )
        assert first.id != second.id
        decisions = dp.get_decisions(db, tenant_id, session_id, finding_id=finding_id)
        assert [item.decision for item in decisions] == ["REJECTED", "CONFIRMED"]
    finally:
        db.close()


def test_decision_evidence_foreign_key_integrity():
    tenant_id, _, db = _account("evidence")
    try:
        session_id, finding_id = _seed(db, tenant_id)
        run, _ = dp.create_decision_run(
            db, tenant_id=tenant_id, session_id=session_id,
            input_fingerprint="fp", configuration_hash="cfg",
        )
        decision = dp.create_decision(
            db, tenant_id=tenant_id, session_id=session_id,
            decision_run_id=run.id, finding_id=finding_id, decision="CONFIRMED",
        )
        evidence = dp.create_decision_evidence(
            db, tenant_id=tenant_id, decision_id=decision.id,
            file_path="services/api.py", start_line=1, end_line=2,
            quote="resource = repository.get()", validation_status="VALID",
        )
        assert evidence.validation_status == "VALID"

        # 不存在的 Decision 不能挂证据。
        with pytest.raises(ValueError):
            dp.create_decision_evidence(
                db, tenant_id=tenant_id, decision_id=str(uuid.uuid4()),
                file_path="x.py",
            )
    finally:
        db.close()


def test_human_decision_append_only_and_effective():
    tenant_id, user_id, db = _account("human")
    try:
        session_id, finding_id = _seed(db, tenant_id)
        run, _ = dp.create_decision_run(
            db, tenant_id=tenant_id, session_id=session_id,
            input_fingerprint="fp", configuration_hash="cfg",
        )
        decision = dp.create_decision(
            db, tenant_id=tenant_id, session_id=session_id,
            decision_run_id=run.id, finding_id=finding_id, decision="NEEDS_HUMAN",
        )
        human = dp.append_human_decision(
            db, tenant_id=tenant_id, decision_id=decision.id,
            actor_user_id=user_id, action="OVERRIDE",
            new_decision="CONFIRMED", reason="人工核实确实存在越权",
        )
        assert human.previous_decision == "NEEDS_HUMAN"
        assert human.new_decision == "CONFIRMED"

        # Reviewer 原始裁决不被改写。
        decisions = dp.get_decisions(db, tenant_id, session_id, finding_id=finding_id)
        assert decisions[0].decision == "NEEDS_HUMAN"

        history = dp.get_decision_history(db, tenant_id, decision.id)
        assert len(history["humanDecisions"]) == 1
        assert history["effectiveDecision"] == "CONFIRMED"
        assert history["decision"]["decision"] == "NEEDS_HUMAN"

        # 非法动作拒绝。
        with pytest.raises(ValueError):
            dp.append_human_decision(
                db, tenant_id=tenant_id, decision_id=decision.id,
                actor_user_id=user_id, action="DELETE_EVERYTHING",
            )
    finally:
        db.close()


def test_cross_session_finding_rejected():
    tenant_id, _, db = _account("crosssession")
    try:
        session_a, _ = _seed(db, tenant_id, session_tag="a")
        _, finding_b = _seed(db, tenant_id, session_tag="b")
        run, _ = dp.create_decision_run(
            db, tenant_id=tenant_id, session_id=session_a,
            input_fingerprint="fp", configuration_hash="cfg",
        )
        with pytest.raises(ValueError):
            dp.create_decision(
                db, tenant_id=tenant_id, session_id=session_a,
                decision_run_id=run.id, finding_id=finding_b, decision="CONFIRMED",
            )
    finally:
        db.close()


def test_cross_tenant_finding_rejected():
    tenant_a, _, db_a = _account("tenant-a")
    tenant_b, _, db_b = _account("tenant-b")
    try:
        session_a, _ = _seed(db_a, tenant_a, session_tag="a")
        _, finding_b = _seed(db_b, tenant_b, session_tag="b")
        run, _ = dp.create_decision_run(
            db_a, tenant_id=tenant_a, session_id=session_a,
            input_fingerprint="fp", configuration_hash="cfg",
        )
        # 租户 A 的调用方试图裁决租户 B 的 Finding。
        with pytest.raises(ValueError):
            dp.create_decision(
                db_a, tenant_id=tenant_a, session_id=session_a,
                decision_run_id=run.id, finding_id=finding_b, decision="CONFIRMED",
            )
    finally:
        db_a.close()
        db_b.close()


def test_transaction_rollback_leaves_no_rows():
    tenant_id, _, db = _account("rollback")
    try:
        session_id, finding_id = _seed(db, tenant_id)
        run, _ = dp.create_decision_run(
            db, tenant_id=tenant_id, session_id=session_id,
            input_fingerprint="fp", configuration_hash="cfg",
        )
        db.commit()
        dp.create_decision(
            db, tenant_id=tenant_id, session_id=session_id,
            decision_run_id=run.id, finding_id=finding_id, decision="CONFIRMED",
        )
        db.rollback()
        rows = dp.get_decisions(db, tenant_id, session_id, finding_id=finding_id)
        assert rows == []
    finally:
        db.close()


def test_tenant_isolation_via_rls():
    tenant_a, _, db_a = _account("rls-a")
    tenant_b, _, db_b = _account("rls-b")
    try:
        session_a, finding_a = _seed(db_a, tenant_a, session_tag="a")
        run, _ = dp.create_decision_run(
            db_a, tenant_id=tenant_a, session_id=session_a,
            input_fingerprint="fp", configuration_hash="cfg",
        )
        dp.create_decision(
            db_a, tenant_id=tenant_a, session_id=session_a,
            decision_run_id=run.id, finding_id=finding_a, decision="CONFIRMED",
        )
        db_a.commit()

        # 以非超级用户 ipx_app 连接、即便忘写 tenant_id 过滤，也读不到他租户行。
        def _count(tenant_id: str, table: str) -> int:
            with runtime_connection() as runtime:
                runtime.execute(
                    "SELECT set_config('app.tenant_id', %s::text, false)", (str(tenant_id),)
                )
                runtime.commit()
                cursor = runtime.execute(f"SELECT COUNT(*) FROM {table}")
                return cursor.fetchone()[0]

        assert _count(tenant_a, "change_review_decision_runs") == 1
        assert _count(tenant_b, "change_review_decision_runs") == 0
        assert _count(tenant_a, "change_review_decisions") == 1
        assert _count(tenant_b, "change_review_decisions") == 0
    finally:
        db_a.close()
        db_b.close()


def test_schema_contract_and_migration_consistency():
    from pathlib import Path

    root = Path(__file__).resolve().parents[3]
    py_migration = root / "deployments/postgres/migrations/V105__change_review_decisions.sql"
    java_migration = (
        root / "services/identity-java/src/main/resources/db/migration/V105__change_review_decisions.sql"
    )
    assert py_migration.exists() and java_migration.exists()
    assert py_migration.read_text(encoding="utf-8") == java_migration.read_text(encoding="utf-8")

    from services.api.database import REQUIRED_SCHEMA_VERSION

    # 常量必须不低于本批次引入的 V105；等值契约由 tests/test_schema_version.py
    # （常量 == 全库最新迁移版本）承担，避免并行轨道推进版本时此测试误报。
    assert REQUIRED_SCHEMA_VERSION >= 105

    for table in (
        "change_review_decision_runs",
        "change_review_decisions",
        "change_review_decision_evidence",
        "change_review_human_decisions",
    ):
        with runtime_connection() as runtime:
            runtime.execute("SELECT set_config('app.tenant_id', %s::text, false)", ("",))
            runtime.commit()
            cursor = runtime.execute(
                "SELECT COUNT(*) FROM pg_policies WHERE tablename=%s AND policyname='tenant_isolation'",
                (table,),
            )
            assert cursor.fetchone()[0] == 1, f"{table} 缺少 tenant_isolation RLS 策略"
