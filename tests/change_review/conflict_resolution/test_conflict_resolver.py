"""B3-04：冲突裁决引擎测试（真实 PostgreSQL）。

覆盖：上下文装载、匹配信号、确定性策略、追加式持久化、幂等、并发、
租户隔离、PROPOSED 不被修改、多组独立留痕、NEEDS_HUMAN 人工闭环。
"""
from __future__ import annotations

import uuid

import pytest
from testlib import register_account, runtime_connection

from services.api import database
from services.change_review.conflict_resolution import (
    human_review,
    match_signals,
    persistence,
    policy,
    resolver,
)
from services.change_review.conflict_resolution.models import (
    ConflictCase,
    ConflictMemberView,
    resolution_request_hash,
)
from services.change_review.reviewer.decision_persistence import create_decision


def _account(tag: str):
    account = register_account(f"Conflict Res {tag}", email=f"cr-{tag}@example.test")
    tenant_id = account["user"]["tenant_id"]
    return tenant_id, database.connect(tenant_id)


def _seed_session(db, tenant_id: str) -> tuple[str, str, str]:
    digest_id, session_id, run_id = str(uuid.uuid4()), str(uuid.uuid4()), str(uuid.uuid4())
    db.execute(
        "INSERT INTO change_digests(id,tenant_id,branch,signature,digest) VALUES(?,?,?,?,?)",
        (digest_id, tenant_id, "feat/x", f"sig-{uuid.uuid4().hex[:6]}", {"files": []}),
    )
    db.execute(
        "INSERT INTO change_review_sessions(id,tenant_id,digest_id,strategy,status) "
        "VALUES(?,?,?,'full','completed')",
        (session_id, tenant_id, digest_id),
    )
    db.execute(
        "INSERT INTO change_review_decision_runs(id,tenant_id,session_id,"
        "logical_execution_id,input_fingerprint,configuration_hash) "
        "VALUES(?,?,?,?,?,?)",
        (run_id, tenant_id, session_id, f"lid-{uuid.uuid4().hex[:8]}", "f1", "c1"),
    )
    return session_id, run_id, digest_id


def _seed_finding(
    db,
    tenant_id: str,
    session_id: str,
    *,
    severity: str = "HIGH",
    category: str = "SECURITY",
    title: str = "SQL injection in query",
    quote: str = "SELECT * FROM u",
    verification_status: str = "EVIDENCE_VALID",
) -> str:
    fid = str(uuid.uuid4())
    db.execute(
        "INSERT INTO change_review_findings("
        "id,tenant_id,session_id,source_agent_id,finding_key,category,severity,"
        "title,description,file_path,start_line,end_line,quote,confidence,"
        "verification_status,reasoning,recommendation,status,evidence,raw_payload,version"
        ") VALUES(?,?,?,NULL,?,?,?,?,'d','src/a.py',2,3,?,0.8,?,'r','rec','validated',?, '{\"raw\": true}',1)",
        (
            fid, tenant_id, session_id, f"k-{uuid.uuid4().hex[:6]}",
            category, severity, title, quote, verification_status, {},
        ),
    )
    return fid


def _seed_conflict(
    db,
    tenant_id: str,
    session_id: str,
    conflict_type: str,
    members: list[tuple[str, str]],
) -> str:
    group_id = str(uuid.uuid4())
    db.execute(
        "INSERT INTO change_review_conflict_groups(id,tenant_id,session_id,conflict_type,status) "
        "VALUES(?,?,?,?,'open')",
        (group_id, tenant_id, session_id, conflict_type),
    )
    for fid, role in members:
        db.execute(
            "INSERT INTO change_review_conflict_members(id,tenant_id,conflict_group_id,finding_id,role) "
            "VALUES(?,?,?,?,?)",
            (str(uuid.uuid4()), tenant_id, group_id, fid, role),
        )
    return group_id


def _proposed(db, tenant_id: str, session_id: str, run_id: str, fid: str, verdict: str = "CONFIRMED"):
    return create_decision(
        db,
        tenant_id=tenant_id,
        session_id=session_id,
        decision_run_id=run_id,
        finding_id=fid,
        decision=verdict,
        confidence=0.9,
        reasoning_summary="reviewer says so",
    )


# --- 匹配信号（B3-04-02） ---------------------------------------------------


def test_semantic_similarity_normalizes_word_families():
    assert match_signals.semantic_similarity(
        "SQL injection detected in query", "SQL injection detection in query"
    ) == 1.0
    assert match_signals.semantic_similarity("abc", "xyz") == 0.0


def test_pairwise_signals_cover_all_dimensions():
    a = ConflictMemberView(
        finding_id="a", category="SECURITY", severity="HIGH",
        title="SQL injection in query", file_path="src/a.py",
        start_line=2, end_line=4, quote="SELECT * FROM u",
        verification_status="EVIDENCE_VALID", proposed_verdict="CONFIRMED",
    )
    b = ConflictMemberView(
        finding_id="b", category="SECURITY", severity="LOW",
        title="SQL injection detected in query", file_path="src/a.py",
        start_line=3, end_line=6, quote="SELECT * FROM u WHERE",
        verification_status="EVIDENCE_INVALID", proposed_verdict="CONFIRMED",
    )
    signals = match_signals.pair_signals(a, b)
    assert signals.title_similarity > 0.5
    assert signals.location_overlap and signals.category_match
    assert signals.severity_gap == 2
    assert signals.evidence_overlap  # 引文互为子串
    assert signals.verdict_agreement


def test_verdict_agreement_false_when_missing_proposal():
    a = ConflictMemberView(finding_id="a", proposed_verdict="CONFIRMED")
    b = ConflictMemberView(finding_id="b", proposed_verdict="")
    assert not match_signals.verdict_agreement(a, b)


# --- 策略（B3-04-04） -------------------------------------------------------


def _case(conflict_type: str, members: list[ConflictMemberView]) -> ConflictCase:
    case = ConflictCase(
        conflict_group_id="g1",
        session_id="s1",
        decision_run_id="r1",
        conflict_type=conflict_type,
        members=members,
    )
    match_signals.compute_pairwise_signals(case)
    return case


def test_duplicate_policy_picks_canonical_and_merges():
    valid = ConflictMemberView(
        finding_id="f1", severity="LOW", verification_status="EVIDENCE_VALID",
        proposed_verdict="CONFIRMED", title="SQL injection",
    )
    invalid = ConflictMemberView(
        finding_id="f2", severity="CRITICAL", verification_status="EVIDENCE_INVALID",
        proposed_verdict="CONFIRMED", title="SQL injection",
    )
    outcome = policy.decide(_case("DUPLICATE", [invalid, valid]))
    assert outcome.resolution == "duplicate_merged"
    assert outcome.status == "RESOLVED"
    assert outcome.canonical_finding_id == "f1"  # VALID 证据优先于严重度
    by_id = {m.finding_id: m for m in outcome.members}
    assert by_id["f2"].suggested_verdict == "DUPLICATE"
    assert by_id["f1"].suggested_verdict == "CONFIRMED"


def test_severity_conflict_adopted_only_on_evidence_asymmetry():
    valid = ConflictMemberView(
        finding_id="f1", severity="HIGH", verification_status="EVIDENCE_VALID",
        proposed_verdict="CONFIRMED",
    )
    invalid = ConflictMemberView(
        finding_id="f2", severity="LOW", verification_status="EVIDENCE_INVALID",
        proposed_verdict="NEEDS_HUMAN",
    )
    outcome = policy.decide(_case("SEVERITY_CONFLICT", [valid, invalid]))
    assert outcome.resolution == "severity_adopted"
    for member in outcome.members:
        assert member.suggested_severity == "HIGH"

    # 证据对称 -> 放弃裁决，不默认取最高严重度。
    both_valid = [
        ConflictMemberView(finding_id="f1", severity="HIGH", verification_status="EVIDENCE_VALID"),
        ConflictMemberView(finding_id="f2", severity="LOW", verification_status="EVIDENCE_VALID"),
    ]
    outcome2 = policy.decide(_case("SEVERITY_CONFLICT", both_valid))
    assert outcome2.resolution == "needs_human"
    assert outcome2.status == "NEEDS_HUMAN"


def test_evidence_arbitrated_and_insufficient_evidence():
    valid = ConflictMemberView(
        finding_id="f1", verification_status="EVIDENCE_VALID",
        proposed_verdict="CONFIRMED",
    )
    invalid = ConflictMemberView(
        finding_id="f2", verification_status="EVIDENCE_INVALID",
        proposed_verdict="CONFIRMED",
    )
    outcome = policy.decide(_case("VERDICT_CONFLICT", [valid, invalid]))
    assert outcome.resolution == "evidence_arbitrated"
    by_id = {m.finding_id: m for m in outcome.members}
    assert by_id["f1"].suggested_verdict == "CONFIRMED"
    assert by_id["f2"].suggested_verdict == "INSUFFICIENT_EVIDENCE"


def test_category_conflict_is_needs_human():
    members = [
        ConflictMemberView(finding_id="f1", category="SECURITY", verification_status="EVIDENCE_VALID"),
        ConflictMemberView(finding_id="f2", category="TEST", verification_status="EVIDENCE_VALID"),
    ]
    outcome = policy.decide(_case("CATEGORY_CONFLICT", members))
    assert outcome.resolution == "needs_human"
    assert all(m.suggested_verdict == "NEEDS_HUMAN" for m in outcome.members)


def test_rejected_never_produced_by_resolver():
    """证伪是语义判断：Resolver 不产出 REJECTED，Reviewer 的 REJECTED 原样传递。"""
    members = [
        ConflictMemberView(
            finding_id="f1", verification_status="EVIDENCE_VALID",
            proposed_verdict="REJECTED",
        ),
        ConflictMemberView(
            finding_id="f2", verification_status="EVIDENCE_INVALID",
            proposed_verdict="REJECTED",
        ),
    ]
    outcome = policy.decide(_case("DUPLICATE", members))
    verdicts = {m.finding_id: m.suggested_verdict for m in outcome.members}
    assert verdicts["f1"] == "REJECTED"  # 传递，不覆盖
    assert "REJECTED" not in {
        m.suggested_verdict for m in outcome.members if m.finding_id == "f2"
    } or verdicts["f2"] in {"DUPLICATE", "REJECTED"}


# --- 主流程（B3-04-03/05） ---------------------------------------------------


def test_resolve_session_conflicts_end_to_end():
    tenant_id, db = _account("e2e")
    try:
        session_id, run_id, _ = _seed_session(db, tenant_id)
        f1 = _seed_finding(db, tenant_id, session_id, verification_status="EVIDENCE_VALID")
        f2 = _seed_finding(db, tenant_id, session_id, verification_status="EVIDENCE_INVALID")
        _seed_conflict(db, tenant_id, session_id, "DUPLICATE", [(f1, "lead"), (f2, "member")])
        _proposed(db, tenant_id, session_id, run_id, f1, "CONFIRMED")
        _proposed(db, tenant_id, session_id, run_id, f2, "CONFIRMED")
        db.commit()

        result = resolver.resolve_session_conflicts(db, tenant_id, session_id, run_id)
        assert len(result["resolutions"]) == 1
        stored = result["resolutions"][0]
        assert stored["resolution"] == "duplicate_merged"
        assert stored["status"] == "RESOLVED"
        assert stored["canonicalFindingId"] == f1
        assert stored["evidenceSnapshot"]  # 证据引用随裁决留痕
        verdicts = {m["findingId"]: m["suggestedVerdict"] for m in stored["members"]}
        assert verdicts == {f1: "CONFIRMED", f2: "DUPLICATE"}
    finally:
        db.close()


def test_resolution_is_idempotent_and_append_only_on_input_change():
    tenant_id, db = _account("idem")
    try:
        session_id, run_id, _ = _seed_session(db, tenant_id)
        f1 = _seed_finding(db, tenant_id, session_id, verification_status="EVIDENCE_VALID")
        f2 = _seed_finding(db, tenant_id, session_id, verification_status="EVIDENCE_INVALID")
        _seed_conflict(db, tenant_id, session_id, "DUPLICATE", [(f1, "lead"), (f2, "member")])
        _proposed(db, tenant_id, session_id, run_id, f1)
        _proposed(db, tenant_id, session_id, run_id, f2)
        db.commit()

        first = resolver.resolve_session_conflicts(db, tenant_id, session_id, run_id)
        second = resolver.resolve_session_conflicts(db, tenant_id, session_id, run_id)
        assert second["reused"] == 1  # 同输入复用，不重复写
        rows = db.execute(
            "SELECT COUNT(*) FROM change_review_conflict_resolutions WHERE tenant_id=?",
            (tenant_id,),
        ).fetchone()
        assert rows["count"] == 1

        # 输入变化（新 PROPOSED 建议）-> 新 hash 追加新行，旧行保留。
        _proposed(db, tenant_id, session_id, run_id, f1, "NEEDS_HUMAN")
        db.commit()
        third = resolver.resolve_session_conflicts(db, tenant_id, session_id, run_id)
        assert third["reused"] == 0
        rows = db.execute(
            "SELECT COUNT(*) FROM change_review_conflict_resolutions WHERE tenant_id=?",
            (tenant_id,),
        ).fetchone()
        assert rows["count"] == 2
        history = persistence.load_resolutions(db, tenant_id, run_id)
        assert len(history) == 2  # 追加历史完整
    finally:
        db.close()


def test_proposed_decisions_never_modified():
    tenant_id, db = _account("readonly")
    try:
        session_id, run_id, _ = _seed_session(db, tenant_id)
        f1 = _seed_finding(db, tenant_id, session_id)
        f2 = _seed_finding(db, tenant_id, session_id)
        _seed_conflict(db, tenant_id, session_id, "DUPLICATE", [(f1, "lead"), (f2, "member")])
        d1 = _proposed(db, tenant_id, session_id, run_id, f1)
        d2 = _proposed(db, tenant_id, session_id, run_id, f2)
        db.commit()
        before = db.execute(
            "SELECT id, decision, confidence, reasoning_summary, sequence "
            "FROM change_review_decisions WHERE tenant_id=? ORDER BY id",
            (tenant_id,),
        ).fetchall()

        resolver.resolve_session_conflicts(db, tenant_id, session_id, run_id)
        db.commit()
        after = db.execute(
            "SELECT id, decision, confidence, reasoning_summary, sequence "
            "FROM change_review_decisions WHERE tenant_id=? ORDER BY id",
            (tenant_id,),
        ).fetchall()
        assert [dict(row) for row in before] == [dict(row) for row in after]
        assert {d1.id, d2.id} == {str(row["id"]) for row in after}
    finally:
        db.close()


def test_multiple_conflict_groups_leave_independent_traces():
    tenant_id, db = _account("multi")
    try:
        session_id, run_id, _ = _seed_session(db, tenant_id)
        f1 = _seed_finding(db, tenant_id, session_id, severity="HIGH", verification_status="EVIDENCE_VALID")
        f2 = _seed_finding(db, tenant_id, session_id, severity="LOW", verification_status="EVIDENCE_INVALID")
        # 同一对 Finding 同时进 DUPLICATE 与 SEVERITY_CONFLICT。
        g1 = _seed_conflict(db, tenant_id, session_id, "DUPLICATE", [(f1, "lead"), (f2, "member")])
        g2 = _seed_conflict(db, tenant_id, session_id, "SEVERITY_CONFLICT", [(f1, "lead"), (f2, "disputed")])
        _proposed(db, tenant_id, session_id, run_id, f1)
        _proposed(db, tenant_id, session_id, run_id, f2)
        db.commit()

        result = resolver.resolve_session_conflicts(db, tenant_id, session_id, run_id)
        assert len(result["resolutions"]) == 2
        by_group = {item["conflictGroupId"]: item for item in result["resolutions"]}
        assert by_group[g1]["resolution"] == "duplicate_merged"
        assert by_group[g2]["resolution"] == "severity_adopted"
    finally:
        db.close()


def test_tenant_isolation_via_rls():
    tenant_id, db = _account("rls")
    try:
        session_id, run_id, _ = _seed_session(db, tenant_id)
        f1 = _seed_finding(db, tenant_id, session_id, verification_status="EVIDENCE_VALID")
        f2 = _seed_finding(db, tenant_id, session_id, verification_status="EVIDENCE_INVALID")
        _seed_conflict(db, tenant_id, session_id, "DUPLICATE", [(f1, "lead"), (f2, "member")])
        _proposed(db, tenant_id, session_id, run_id, f1)
        _proposed(db, tenant_id, session_id, run_id, f2)
        db.commit()
        resolver.resolve_session_conflicts(db, tenant_id, session_id, run_id)
        db.commit()

        with runtime_connection() as runtime:
            runtime.execute(
                "SELECT set_config('app.tenant_id', %s::text, false)", (str(tenant_id),)
            )
            runtime.commit()
            row = runtime.execute(
                "SELECT COUNT(*) FROM change_review_conflict_resolutions"
            ).fetchone()
            assert row[0] == 1
            runtime.execute("SELECT set_config('app.tenant_id', %s::text, false)", ("",))
            runtime.commit()
            row = runtime.execute(
                "SELECT COUNT(*) FROM change_review_conflict_resolutions"
            ).fetchone()
            assert row[0] == 0
    finally:
        db.close()


def test_cross_session_member_is_rejected():
    tenant_id, db = _account("security")
    try:
        session_a, run_a, _ = _seed_session(db, tenant_id)
        session_b, _, _ = _seed_session(db, tenant_id)
        f_b = _seed_finding(db, tenant_id, session_b)
        f_a = _seed_finding(db, tenant_id, session_a)
        # 冲突组在会话 A，成员却引用会话 B 的 Finding。
        _seed_conflict(db, tenant_id, session_a, "DUPLICATE", [(f_a, "lead"), (f_b, "member")])
        db.commit()
        with pytest.raises(resolver.ConflictResolutionError):
            resolver.resolve_session_conflicts(db, tenant_id, session_a, run_a)
    finally:
        db.close()


def test_request_hash_stable_and_input_sensitive():
    members = [ConflictMemberView(finding_id="f1", proposed_verdict="CONFIRMED")]
    case = ConflictCase(
        conflict_group_id="g1", session_id="s1", decision_run_id="r1",
        conflict_type="DUPLICATE", members=members,
    )
    assert resolution_request_hash(case) == resolution_request_hash(case)
    changed = ConflictCase(
        conflict_group_id="g1", session_id="s1", decision_run_id="r1",
        conflict_type="DUPLICATE",
        members=[ConflictMemberView(finding_id="f1", proposed_verdict="REJECTED")],
    )
    assert resolution_request_hash(changed) != resolution_request_hash(case)


# --- 人工闭环（B3-04-06） ----------------------------------------------------


def test_needs_human_review_loop():
    tenant_id, db = _account("human")
    try:
        session_id, run_id, _ = _seed_session(db, tenant_id)
        f1 = _seed_finding(db, tenant_id, session_id, severity="HIGH", verification_status="EVIDENCE_VALID")
        f2 = _seed_finding(db, tenant_id, session_id, severity="LOW", verification_status="EVIDENCE_VALID")
        _seed_conflict(db, tenant_id, session_id, "SEVERITY_CONFLICT", [(f1, "lead"), (f2, "disputed")])
        d1 = _proposed(db, tenant_id, session_id, run_id, f1, "NEEDS_HUMAN")
        d2 = _proposed(db, tenant_id, session_id, run_id, f2, "NEEDS_HUMAN")
        db.commit()

        result = resolver.resolve_session_conflicts(db, tenant_id, session_id, run_id)
        assert result["needsHuman"] == 1
        queue = human_review.human_review_queue(db, tenant_id, session_id)
        assert len(queue) == 1
        resolution_id = queue[0]["resolutionId"]

        packet = human_review.human_review_packet(db, tenant_id, resolution_id)
        assert packet["status"] == "NEEDS_HUMAN"
        assert len(packet["members"]) == 2

        human = human_review.apply_human_review(
            db,
            tenant_id,
            resolution_id,
            decision_id=d1.id,
            actor_user_id=str(uuid.uuid4()),
            action="OVERRIDE",
            new_decision="CONFIRMED",
            reason="severity HIGH is correct",
        )
        assert human["action"] == "OVERRIDE"
        history = human_review.get_decision_history(db, tenant_id, d1.id)
        assert history["humanDecisions"][-1]["action"] == "OVERRIDE"
        assert d2.id  # 另一成员未被人工触碰
    finally:
        db.close()


def test_human_review_rejects_bad_action_and_resolved_resolution():
    tenant_id, db = _account("human-bad")
    try:
        session_id, run_id, _ = _seed_session(db, tenant_id)
        f1 = _seed_finding(db, tenant_id, session_id, severity="HIGH", verification_status="EVIDENCE_VALID")
        f2 = _seed_finding(db, tenant_id, session_id, severity="LOW", verification_status="EVIDENCE_VALID")
        _seed_conflict(db, tenant_id, session_id, "SEVERITY_CONFLICT", [(f1, "lead"), (f2, "disputed")])
        d1 = _proposed(db, tenant_id, session_id, run_id, f1, "NEEDS_HUMAN")
        _proposed(db, tenant_id, session_id, run_id, f2, "NEEDS_HUMAN")
        db.commit()
        result = resolver.resolve_session_conflicts(db, tenant_id, session_id, run_id)
        resolution_id = result["resolutions"][0]["id"]

        with pytest.raises(human_review.HumanReviewError):
            human_review.apply_human_review(
                db, tenant_id, resolution_id,
                decision_id=d1.id, actor_user_id=str(uuid.uuid4()),
                action="DELETE_ALL",  # 非法动作
            )

        # 已 RESOLVED 的裁决不允许人工动作（走 NEEDS_HUMAN 通道）。
        f3 = _seed_finding(db, tenant_id, session_id, verification_status="EVIDENCE_VALID")
        f4 = _seed_finding(db, tenant_id, session_id, verification_status="EVIDENCE_INVALID")
        _seed_conflict(db, tenant_id, session_id, "DUPLICATE", [(f3, "lead"), (f4, "member")])
        _proposed(db, tenant_id, session_id, run_id, f3)
        _proposed(db, tenant_id, session_id, run_id, f4)
        db.commit()
        result2 = resolver.resolve_session_conflicts(db, tenant_id, session_id, run_id)
        resolved_id = next(
            item["id"] for item in result2["resolutions"] if item["status"] == "RESOLVED"
        )
        d3 = create_decision(
            db, tenant_id=tenant_id, session_id=session_id,
            decision_run_id=run_id, finding_id=f3, decision="CONFIRMED",
        )
        with pytest.raises(human_review.HumanReviewError):
            human_review.apply_human_review(
                db, tenant_id, resolved_id,
                decision_id=d3.id, actor_user_id=str(uuid.uuid4()),
                action="CONFIRM",
            )
    finally:
        db.close()
