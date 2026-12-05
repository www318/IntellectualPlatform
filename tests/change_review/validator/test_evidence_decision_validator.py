"""B3-05-02/03：Evidence Validator + Decision Validator 测试（纯内存）。

含攻击场景一（伪造行号）、二（伪造引文）、高置信度不豁免证据。
"""
from __future__ import annotations

from services.change_review.reviewer.models import ContextEvidence
from services.change_review.validator.decision_validator import (
    evidence_supported,
    has_counter_evidence,
    validate_confidence,
    validate_finding_exists,
    validate_verdict_rule,
)
from services.change_review.validator.evidence_validator import (
    EXACT_MATCH,
    NORMALIZED_MATCH,
    NOT_FOUND,
    PARTIAL_MATCH,
    SOURCE_MISSING,
    compare_excerpt,
    normalize_path,
    validate_evidence,
    validate_file_path,
    validate_line_range,
)
from services.change_review.validator.enums import CheckStatus, FailureCode

DIFF = (
    "@@ -1,3 +1,4 @@\n"
    " def auth(user):\n"
    "-    query = f\"SELECT * FROM u WHERE id={user.id}\"\n"
    "+    query = f\"SELECT * FROM users WHERE id={user.id}\"\n"
    "+    log(query)\n"
    "     return db.run(query)\n"
)

FILES = {"src/auth.py": {"path": "src/auth.py", "diff": DIFF}}


# --- 文件路径（§4.1）：20 例组之一 -------------------------------------------

def test_file_path_in_digest():
    ok, failure = validate_file_path(FILES, "src/auth.py")
    assert ok and failure == ""


def test_file_path_normalization():
    assert normalize_path("./src/auth.py") == "src/auth.py"
    assert normalize_path("src\\auth.py") == "src/auth.py"
    ok, _ = validate_file_path(FILES, "./src//auth.py")
    assert ok


def test_file_path_traversal_rejected():
    ok, failure = validate_file_path(FILES, "../secrets/auth.py")
    assert not ok and failure == FailureCode.FILE_NOT_IN_DIGEST
    ok, _ = validate_file_path(FILES, "src/../../etc/passwd")
    assert not ok


def test_file_path_not_in_digest():
    ok, failure = validate_file_path(FILES, "src/ghost.py")
    assert not ok and failure == FailureCode.FILE_NOT_IN_DIGEST


def test_evidence_without_path_reports_missing_evidence():
    """空路径是证据缺失，不能报成「文件不在 Digest」。"""
    evidence = ContextEvidence(
        file_path="",
        start_line=None,
        end_line=None,
        quote="",
        evidence_type="finding",
        source_status="INVALID",
    )
    checks = validate_evidence(evidence, FILES)
    assert checks[0].status == CheckStatus.FAIL
    assert checks[0].failure_code == FailureCode.EVIDENCE_NOT_FOUND
    assert checks[0].details == "证据缺少文件路径"


def test_file_path_rename_old_or_new_accepted():
    files = dict(FILES)
    files["src/auth_new.py"] = {"path": "src/auth_new.py", "diff": DIFF, "renamedFrom": "src/auth.py"}
    ok, _ = validate_file_path(files, "src/auth.py")   # 旧路径
    assert ok
    ok, _ = validate_file_path(files, "src/auth_new.py")  # 新路径
    assert ok


# --- 行号（§4.2）：攻击场景一 -------------------------------------------------

def test_line_range_valid():
    ok, _ = validate_line_range(DIFF, 1, 3)
    assert ok


def test_attack_forged_line_number_rejected():
    """攻击场景一：line=999999 -> INVALID_LINE_RANGE。"""
    ok, failure = validate_line_range(DIFF, 999999, 999999)
    assert not ok and failure == FailureCode.INVALID_LINE_RANGE


def test_line_range_inverted_rejected():
    ok, failure = validate_line_range(DIFF, 5, 2)
    assert not ok and failure == FailureCode.INVALID_LINE_RANGE


def test_line_range_zero_rejected():
    ok, failure = validate_line_range(DIFF, 0, 1)
    assert not ok and failure == FailureCode.INVALID_LINE_RANGE


def test_line_range_absent_is_allowed():
    ok, _ = validate_line_range(DIFF, None, None)
    assert ok


# --- 引文比对（§4.3）：攻击场景二 --------------------------------------------

def test_quote_exact_match():
    assert compare_excerpt(DIFF, "SELECT * FROM users WHERE id=", 2, 3) == EXACT_MATCH


def test_quote_normalized_match():
    assert compare_excerpt(DIFF, "select   *   from users where id=", 2, 3) == NORMALIZED_MATCH


def test_quote_partial_match_multi_line():
    assert compare_excerpt(DIFF, "SELECT * FROM users WHERE id=\nnonexistent()", 2, 3) == PARTIAL_MATCH


def test_attack_forged_quote_rejected():
    """攻击场景二：文件存在、行号存在、引文不存在 -> EVIDENCE_NOT_FOUND。"""
    assert compare_excerpt(DIFF, "verify_user(token)", 2, 3) == NOT_FOUND
    evidence = ContextEvidence(
        file_path="src/auth.py", start_line=2, end_line=3,
        quote="verify_user(token)", evidence_type="finding",
    )
    checks = validate_evidence(evidence, FILES)
    quote_check = next(c for c in checks if c.check_code == "QUOTE_LOCATED")
    assert quote_check.status == CheckStatus.FAIL
    assert quote_check.failure_code == FailureCode.EVIDENCE_NOT_FOUND


def test_quote_empty_is_not_found():
    assert compare_excerpt(DIFF, "", 1, 2) == NOT_FOUND


def test_quote_source_missing_when_diff_has_no_visible_lines():
    assert compare_excerpt("@@ -0,0 +0,0 @@", "anything", 1, 1) == SOURCE_MISSING


# --- 证据指纹（§4.4） --------------------------------------------------------

def test_excerpt_hash_mismatch_is_stale():
    evidence = ContextEvidence(
        file_path="src/auth.py", start_line=2, end_line=3,
        quote="SELECT * FROM users WHERE id=",
    )
    checks = validate_evidence(evidence, FILES, stored_excerpt_hash="f" * 64)
    hash_check = next(c for c in checks if c.check_code == "EXCERPT_HASH_MATCH")
    assert hash_check.status == CheckStatus.FAIL
    assert hash_check.failure_code == FailureCode.EXCERPT_STALE


def test_excerpt_hash_match_passes():
    from services.change_review.validator.models import excerpt_hash

    evidence = ContextEvidence(
        file_path="src/auth.py", start_line=2, end_line=3,
        quote="SELECT * FROM users WHERE id=",
    )
    good = excerpt_hash("src/auth.py", 2, 3, "SELECT * FROM users WHERE id=")
    checks = validate_evidence(evidence, FILES, stored_excerpt_hash=good)
    hash_check = next(c for c in checks if c.check_code == "EXCERPT_HASH_MATCH")
    assert hash_check.status == CheckStatus.PASS


def test_missing_file_skips_downstream_checks():
    evidence = ContextEvidence(file_path="ghost.py", start_line=1, end_line=1, quote="x")
    checks = validate_evidence(evidence, FILES)
    statuses = {c.check_code: c.status for c in checks}
    assert statuses["FILE_IN_DIGEST"] == CheckStatus.FAIL
    assert statuses["QUOTE_LOCATED"] == CheckStatus.SKIPPED
    assert statuses["LINE_RANGE"] == CheckStatus.SKIPPED


# --- Finding 存在链（§5.1）：攻击场景三前置 ----------------------------------

def test_finding_exists_pass():
    checks = validate_finding_exists(
        {"tenantId": "t1", "sessionId": "s1"}, tenant_id="t1", session_id="s1"
    )
    assert checks[0].status == CheckStatus.PASS


def test_finding_missing_rejected():
    checks = validate_finding_exists(None, tenant_id="t1", session_id="s1")
    assert checks[0].failure_code == FailureCode.FINDING_MISSING


def test_attack_cross_tenant_finding_rejected():
    checks = validate_finding_exists(
        {"tenantId": "t2", "sessionId": "s1"}, tenant_id="t1", session_id="s1"
    )
    assert checks[0].failure_code == FailureCode.CROSS_TENANT_REFERENCE


def test_cross_session_finding_rejected():
    checks = validate_finding_exists(
        {"tenantId": "t1", "sessionId": "s2"}, tenant_id="t1", session_id="s1"
    )
    assert checks[0].failure_code == FailureCode.CROSS_TENANT_REFERENCE


# --- Verdict 规则（§5.2） ----------------------------------------------------

def test_confirmed_requires_valid_evidence():
    ok = validate_verdict_rule("CONFIRMED", evidence_ok=True,
                               has_counter_evidence=False, duplicate_target_valid=False)
    bad = validate_verdict_rule("CONFIRMED", evidence_ok=False,
                                has_counter_evidence=False, duplicate_target_valid=False)
    assert ok.status == CheckStatus.PASS
    assert bad.status == CheckStatus.FAIL
    assert bad.failure_code == FailureCode.VERDICT_RULE_VIOLATION


def test_rejected_requires_counter_evidence_not_mere_absence():
    """REJECTED 不能仅因找不到证据成立——必须有明确反证。"""
    without = validate_verdict_rule("REJECTED", evidence_ok=False,
                                    has_counter_evidence=False, duplicate_target_valid=False)
    assert without.status == CheckStatus.FAIL
    assert "反证" in without.details or "INSUFFICIENT" in without.details
    with_counter = validate_verdict_rule("REJECTED", evidence_ok=False,
                                         has_counter_evidence=True, duplicate_target_valid=False)
    assert with_counter.status == CheckStatus.PASS


def test_insufficient_evidence_distinct_from_rejected():
    check = validate_verdict_rule("INSUFFICIENT_EVIDENCE", evidence_ok=False,
                                  has_counter_evidence=False, duplicate_target_valid=False)
    assert check.status == CheckStatus.PASS  # 证据不足即可成立


def test_duplicate_requires_valid_target():
    bad = validate_verdict_rule("DUPLICATE", evidence_ok=True,
                                has_counter_evidence=False, duplicate_target_valid=False)
    good = validate_verdict_rule("DUPLICATE", evidence_ok=True,
                                 has_counter_evidence=False, duplicate_target_valid=True)
    assert bad.failure_code == FailureCode.DUPLICATE_TARGET_INVALID
    assert good.status == CheckStatus.PASS


def test_needs_human_and_unknown_verdict():
    check = validate_verdict_rule("NEEDS_HUMAN", evidence_ok=False,
                                  has_counter_evidence=False, duplicate_target_valid=False,
                                  rationale="unclear")
    assert check.status == CheckStatus.PASS
    unknown = validate_verdict_rule("ALWAYS_CONFIRM", evidence_ok=True,
                                    has_counter_evidence=True, duplicate_target_valid=True)
    assert unknown.status == CheckStatus.FAIL


# --- Confidence（§5.3）：高置信度不豁免证据 ---------------------------------

def test_confidence_range_and_precedence():
    assert validate_confidence(0.5).status == CheckStatus.PASS
    assert validate_confidence(1.0).status == CheckStatus.PASS
    assert validate_confidence(0.0).status == CheckStatus.PASS
    assert validate_confidence(1.5).failure_code == FailureCode.CONFIDENCE_OUT_OF_RANGE
    assert validate_confidence(-0.1).failure_code == FailureCode.CONFIDENCE_OUT_OF_RANGE
    # 0.99 + 证据 NOT_FOUND 仍然不能 VALIDATED（证据检查优先）。
    verdict = validate_verdict_rule("CONFIRMED", evidence_ok=False,
                                    has_counter_evidence=False, duplicate_target_valid=False)
    assert verdict.status == CheckStatus.FAIL  # 与 confidence 无关


def test_counter_evidence_requires_valid_status():
    counter_valid = [ContextEvidence(evidence_type="counter", source_status="VALID")]
    counter_invalid = [ContextEvidence(evidence_type="counter", source_status="INVALID")]
    plain = [ContextEvidence(evidence_type="finding", source_status="VALID")]
    assert has_counter_evidence(counter_valid)
    assert not has_counter_evidence(counter_invalid)  # 自报反证不算数
    assert not has_counter_evidence(plain)
    assert evidence_supported(plain)
    assert not evidence_supported([ContextEvidence(source_status="MISSING")])
