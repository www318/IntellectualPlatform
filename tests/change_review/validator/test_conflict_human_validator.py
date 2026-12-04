"""B3-05-04/05：Conflict Validator + Human Validator 测试（纯内存）。

含攻击场景四（冲突成员缺失）、五（人工越权）。
"""
from __future__ import annotations

from services.change_review.validator.conflict_validator import (
    validate_duplicate_merge,
    validate_human_append_only,
    validate_membership,
    validate_severity_adoption,
)
from services.change_review.validator.enums import CheckStatus, FailureCode
from services.change_review.validator.human_validator import (
    HumanAuthority,
    terminal_result_for,
    terminal_status_for,
    route_human_action,
    validate_human_decision,
)

FINDINGS = {
    "A": {"category": "SECURITY", "severity": "HIGH", "title": "SQL injection in query",
          "file_path": "src/auth.py", "start_line": 2, "end_line": 3,
          "quote": "SELECT * FROM users", "verification_status": "EVIDENCE_VALID"},
    "B": {"category": "SECURITY", "severity": "MEDIUM", "title": "SQL injection detected",
          "file_path": "src/auth.py", "start_line": 2, "end_line": 4,
          "quote": "SELECT * FROM users", "verification_status": "EVIDENCE_VALID"},
    "C": {"category": "TEST", "severity": "LOW", "title": "unrelated test gap",
          "file_path": "src/test.py", "start_line": 1, "end_line": 1,
          "quote": "nothing", "verification_status": "EVIDENCE_INVALID"},
}


# --- 成员完整性（§6.1）：攻击场景四 ------------------------------------------

def test_membership_complete_passes():
    check = validate_membership({"A", "B"}, {"A", "B"})
    assert check.status == CheckStatus.PASS


def test_attack_conflict_members_missing():
    """攻击场景四：Group A,B,C 但 Resolution 只有 A,B -> MISMATCH -> NEEDS_HUMAN。"""
    check = validate_membership({"A", "B", "C"}, {"A", "B"})
    assert check.status == CheckStatus.FAIL
    assert check.failure_code == FailureCode.CONFLICT_MEMBERSHIP_MISMATCH
    assert "C" in check.details
    # 引擎聚合该失败码 -> NEEDS_HUMAN（而非 REJECTED）。
    from services.change_review.validator.validation_engine import _HUMAN_NEEDED_FAILURES
    assert FailureCode.CONFLICT_MEMBERSHIP_MISMATCH in _HUMAN_NEEDED_FAILURES


def test_membership_extra_member_mismatch():
    check = validate_membership({"A"}, {"A", "Z"})
    assert check.failure_code == FailureCode.CONFLICT_MEMBERSHIP_MISMATCH


# --- 重复合并（§6.2） --------------------------------------------------------

def test_duplicate_merge_valid_canonical():
    checks = validate_duplicate_merge(
        canonical_finding_id="A",
        group_members={"A", "B"},
        finding_rows=FINDINGS,
    )
    assert all(c.status == CheckStatus.PASS for c in checks if c.check_code == "DUPLICATE_TARGET")


def test_duplicate_merge_missing_canonical():
    checks = validate_duplicate_merge(
        canonical_finding_id=None, group_members={"A", "B"}, finding_rows=FINDINGS,
    )
    assert checks[0].failure_code == FailureCode.DUPLICATE_TARGET_INVALID


def test_duplicate_merge_deleted_target():
    checks = validate_duplicate_merge(
        canonical_finding_id="GONE", group_members={"A", "B"}, finding_rows=FINDINGS,
    )
    assert checks[0].failure_code == FailureCode.DUPLICATE_TARGET_INVALID


def test_duplicate_merge_target_outside_group():
    checks = validate_duplicate_merge(
        canonical_finding_id="C", group_members={"A", "B"}, finding_rows=FINDINGS,
    )
    assert checks[0].failure_code == FailureCode.DUPLICATE_TARGET_INVALID


def test_duplicate_merge_unrelated_member_warns():
    """成员与归并目标无位置/引文/标题关联 -> WARN（建议人工复核）。"""
    rows = dict(FINDINGS)
    rows["D"] = dict(FINDINGS["C"], title="totally different")
    checks = validate_duplicate_merge(
        canonical_finding_id="A", group_members={"A", "D"}, finding_rows=rows,
    )
    linkage = [c for c in checks if c.status == CheckStatus.WARN]
    assert linkage  # 关联性不足留痕


# --- 严重度裁决（§6.3）：不接受直接取最高 ------------------------------------

def test_severity_adoption_requires_evidence_asymmetry():
    good = validate_severity_adoption(
        suggested_severity="HIGH",
        member_severities={"A": "HIGH", "B": "MEDIUM"},
        valid_evidence_member="A",
    )
    assert good.status == CheckStatus.PASS


def test_severity_highest_without_evidence_rejected():
    """HIGH/MEDIUM -> 不意味着 canonical=HIGH；无证据不对称必须拒绝。"""
    bad = validate_severity_adoption(
        suggested_severity="HIGH",
        member_severities={"A": "HIGH", "B": "MEDIUM"},
        valid_evidence_member=None,
    )
    assert bad.status == CheckStatus.FAIL
    assert bad.failure_code == FailureCode.SEVERITY_UNSUPPORTED
    from services.change_review.validator.validation_engine import _HUMAN_NEEDED_FAILURES
    assert FailureCode.SEVERITY_UNSUPPORTED in _HUMAN_NEEDED_FAILURES


def test_severity_adoption_skipped_when_none():
    check = validate_severity_adoption(
        suggested_severity=None,
        member_severities={"A": "HIGH"},
        valid_evidence_member="A",
    )
    assert check.status == CheckStatus.SKIPPED


# --- 人工追加语义（§6.4） ----------------------------------------------------

def test_human_actions_do_not_overwrite_resolution():
    check = validate_human_append_only({"resolution": "needs_human"}, 3)
    assert check.status == CheckStatus.PASS
    assert "3" in check.details


# --- 人工权限（§7）：攻击场景五 ----------------------------------------------

def test_attack_human_unauthorized_action_rejected():
    """攻击场景五：普通成员越权最终裁决 -> 拒绝。"""
    viewer = HumanAuthority(user_id="u1", tenant_id="t1", role="viewer")
    checks = validate_human_decision(
        "OVERRIDE", authority=viewer, expected_tenant_id="t1",
        reason="I say so", previous_decision="", current_state="",
    )
    assert checks[0].status == CheckStatus.FAIL
    assert checks[0].failure_code == FailureCode.HUMAN_AUTHORITY_MISSING


def test_adjudicator_can_decide():
    boss = HumanAuthority(user_id="u2", tenant_id="t1", role="adjudicator")
    checks = validate_human_decision(
        "OVERRIDE", authority=boss, expected_tenant_id="t1",
        reason="verified in source", previous_decision="", current_state="",
    )
    assert checks[0].status == CheckStatus.PASS


def test_reviewer_can_comment_but_not_decide():
    reviewer = HumanAuthority(user_id="u3", tenant_id="t1", role="reviewer")
    note = validate_human_decision(
        "NOTE", authority=reviewer, expected_tenant_id="t1", reason="looks fine",
    )
    assert note[0].status == CheckStatus.PASS
    reject = validate_human_decision(
        "REJECT", authority=reviewer, expected_tenant_id="t1", reason="no",
    )
    assert reject[0].status == CheckStatus.FAIL


def test_cross_tenant_human_rejected():
    outsider = HumanAuthority(user_id="u4", tenant_id="t2", role="adjudicator")
    checks = validate_human_decision(
        "CONFIRM", authority=outsider, expected_tenant_id="t1", reason="ok",
    )
    assert checks[0].failure_code == FailureCode.CROSS_TENANT_REFERENCE


def test_missing_authority_rejected():
    checks = validate_human_decision("CONFIRM", authority=None, expected_tenant_id="t1")
    assert checks[0].failure_code == FailureCode.HUMAN_AUTHORITY_MISSING


def test_reason_required_for_override_reject_escalate():
    boss = HumanAuthority(user_id="u5", tenant_id="t1", role="adjudicator")
    for action in ("OVERRIDE", "REJECT", "ESCALATE"):
        checks = validate_human_decision(
            action, authority=boss, expected_tenant_id="t1", reason="  ",
        )
        assert checks[0].status == CheckStatus.FAIL, action


def test_state_chain_must_link():
    boss = HumanAuthority(user_id="u6", tenant_id="t1", role="adjudicator")
    broken = validate_human_decision(
        "CONFIRM", authority=boss, expected_tenant_id="t1", reason="ok",
        previous_decision="CONFIRMED", current_state="REJECTED",
    )
    assert broken[0].failure_code == FailureCode.VERDICT_RULE_VIOLATION
    linked = validate_human_decision(
        "CONFIRM", authority=boss, expected_tenant_id="t1", reason="ok",
        previous_decision="NEEDS_HUMAN", current_state="NEEDS_HUMAN",
    )
    assert linked[0].status == CheckStatus.PASS


def test_illegal_action_word_rejected():
    boss = HumanAuthority(user_id="u7", tenant_id="t1", role="adjudicator")
    checks = validate_human_decision("DELETE_ALL", authority=boss, expected_tenant_id="t1")
    assert checks[0].failure_code == FailureCode.HUMAN_AUTHORITY_MISSING


# --- 四种人工情况路由（§7） --------------------------------------------------

def test_human_action_routing():
    assert route_human_action("CONFIRM") == "continue"
    assert route_human_action("OVERRIDE", new_decision="CONFIRMED") == "continue"
    assert route_human_action("REJECT") == "rejected"
    assert route_human_action("OVERRIDE", new_decision="") == "suspended"
    assert route_human_action("ESCALATE") == "suspended"
    assert route_human_action("NOTE") == "suspended"


def test_human_terminal_mapping():
    from services.change_review.validator.enums import ExecutionStatus, FinalResult

    assert terminal_status_for("rejected") == ExecutionStatus.REJECTED
    assert terminal_status_for("suspended") == ExecutionStatus.NEEDS_HUMAN
    assert terminal_result_for("rejected") == FinalResult.REJECTED
    assert terminal_result_for("suspended") == FinalResult.NEEDS_HUMAN
    assert terminal_result_for("continue") is None  # 继续验证，不直接定结论
