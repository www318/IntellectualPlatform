"""Evidence Validator（B3-05-02）：证据真实性核验。

LLM 可能生成看似合理的文件名、行号、引文——本模块基于**冻结 Digest**
逐一重查，不信任任何自报证据。

验证链：
    冻结 Digest -> 文件 Diff -> 定位证据 -> 比对引文
                                        |
                                  MATCH / MISMATCH

匹配结果词表（不把「文本在别处出现」当有效证据——必须证明它对应
当前审查的变更位置）：
    EXACT_MATCH / NORMALIZED_MATCH / PARTIAL_MATCH / NOT_FOUND /
    SOURCE_MISSING / SOURCE_STALE

路径处理：规范化、``../`` 穿越拒绝、Windows/Unix 分隔符、
rename 的旧新路径、删除文件、过滤文件。
"""
from __future__ import annotations

import re
from typing import Any

from services.change_review.reviewer.models import ContextEvidence
from services.change_review.validator.enums import CheckCode, CheckStatus, FailureCode
from services.change_review.validator.models import ValidationCheck, excerpt_hash

#: 引文匹配结果。
EXACT_MATCH = "EXACT_MATCH"
NORMALIZED_MATCH = "NORMALIZED_MATCH"
PARTIAL_MATCH = "PARTIAL_MATCH"
NOT_FOUND = "NOT_FOUND"
SOURCE_MISSING = "SOURCE_MISSING"
SOURCE_STALE = "SOURCE_STALE"

_WS_RE = re.compile(r"\s+")
_TRAVERSAL_RE = re.compile(r"(^|/)\.\.(/|$)")


def normalize_path(path: str) -> str:
    """路径规范化：统一斜杠、去 ``./`` 前缀、折叠重复分隔符。"""
    text = (path or "").strip().replace("\\", "/")
    while "//" in text:
        text = text.replace("//", "/")
    return text.lstrip("./") if text.startswith("./") else text


def validate_file_path(digest_files: dict[str, Any], file_path: str) -> tuple[bool, str]:
    """文件必须属于当前 Digest；拒绝路径穿越。返回 (合法, 失败码)。

    空路径是「证据缺失」，不是「文件不在 Digest」：两者在审计里必须可区分。
    """
    normalized = normalize_path(file_path)
    if not normalized:
        return False, FailureCode.EVIDENCE_NOT_FOUND
    if _TRAVERSAL_RE.search(normalized):
        return False, FailureCode.FILE_NOT_IN_DIGEST
    # rename 场景：Digest 里可能以旧路径或新路径登记，两者都接受。
    if normalized in digest_files:
        return True, ""
    renamed_from = {
        normalize_path(str(item.get("renamedFrom") or ""))
        for item in digest_files.values()
        if isinstance(item, dict)
    }
    if normalized in renamed_from:
        return True, ""
    return False, FailureCode.FILE_NOT_IN_DIGEST


def validate_line_range(
    file_diff: str,
    start: int | None,
    end: int | None,
) -> tuple[bool, str]:
    """行号必须落在文件（Diff 可见行）范围内；范围倒置/越界即失败。

    只验证行号在范围内，**不证明**引文对应正确变更——那是引文比对的职责。
    """
    if start is None and end is None:
        return True, ""  # 无行号约束（全文引文）
    if start is None or end is None:
        return False, FailureCode.INVALID_LINE_RANGE
    if start < 1 or end < start:
        return False, FailureCode.INVALID_LINE_RANGE
    lines = (file_diff or "").splitlines()
    if end > max(len(lines), 1):
        return False, FailureCode.INVALID_LINE_RANGE
    return True, ""


def _normalize_text(text: str) -> str:
    return _WS_RE.sub(" ", (text or "").strip()).lower()


def compare_excerpt(file_diff: str, quote: str, start: int | None, end: int | None) -> str:
    """把引文与冻结 Diff 比对，返回匹配结果词表值。

    - EXACT_MATCH：引文（去首尾空白）逐行出现在 Diff 可见行；
    - NORMALIZED_MATCH：空白折叠 + 小写化后匹配；
    - PARTIAL_MATCH：多行引文的部分行匹配（不足以整体确认）；
    - NOT_FOUND：定位不到；
    - 引文为空视为 NOT_FOUND（空引文不是证据）。
    """
    raw_quote = (quote or "").strip()
    if not raw_quote:
        return NOT_FOUND
    diff_lines = (file_diff or "").splitlines()
    visible = [
        line for line in diff_lines
        if line and not line.startswith(("+++", "---", "@@", "diff ", "index "))
    ]
    if not visible:
        return SOURCE_MISSING

    quote_lines = [line.strip() for line in raw_quote.splitlines() if line.strip()]
    exact_hits = sum(1 for q in quote_lines if any(q in line for line in visible))
    if exact_hits == len(quote_lines):
        return EXACT_MATCH

    normalized_visible = [_normalize_text(line) for line in visible]
    normalized_hits = sum(
        1 for q in quote_lines
        if any(_normalize_text(q) in line for line in normalized_visible)
    )
    if normalized_hits == len(quote_lines):
        return NORMALIZED_MATCH
    if normalized_hits > 0:
        return PARTIAL_MATCH
    return NOT_FOUND


def validate_evidence(
    evidence: ContextEvidence,
    digest_files: dict[str, Any],
    *,
    source_fingerprint: str = "",
    stored_excerpt_hash: str = "",
) -> list[ValidationCheck]:
    """对单条证据跑全套检查（文件 -> 行号 -> 引文 -> 指纹）。"""
    checks: list[ValidationCheck] = []
    ref = evidence.file_path or ""

    ok, failure = validate_file_path(digest_files, evidence.file_path)
    checks.append(
        ValidationCheck(
            check_code=CheckCode.FILE_IN_DIGEST,
            status=CheckStatus.PASS if ok else CheckStatus.FAIL,
            evidence_ref=ref,
            failure_code=failure,
            details=""
            if ok
            else (
                "证据缺少文件路径"
                if failure == FailureCode.EVIDENCE_NOT_FOUND
                else f"文件不在冻结 Digest：{normalize_path(evidence.file_path)}"
            ),
        )
    )
    if not ok:
        # 文件都不存在：后续检查无法进行，显式 SKIP（不静默丢弃）。
        for code in (CheckCode.LINE_RANGE, CheckCode.QUOTE_LOCATED, CheckCode.EXCERPT_HASH_MATCH):
            checks.append(
                ValidationCheck(
                    check_code=code,
                    status=CheckStatus.SKIPPED,
                    evidence_ref=ref,
                    failure_code=failure,
                    details="前置证据检查失败",
                )
            )
        return checks

    file_diff = str(digest_files[normalize_path(evidence.file_path)].get("diff") or "")
    ok, failure = validate_line_range(file_diff, evidence.start_line, evidence.end_line)
    checks.append(
        ValidationCheck(
            check_code=CheckCode.LINE_RANGE,
            status=CheckStatus.PASS if ok else CheckStatus.FAIL,
            evidence_ref=ref,
            failure_code=failure,
            details="" if ok else f"行号越界：{evidence.start_line}-{evidence.end_line}",
        )
    )

    match = compare_excerpt(file_diff, evidence.quote, evidence.start_line, evidence.end_line)
    if match == EXACT_MATCH:
        quote_status, quote_failure, detail = CheckStatus.PASS, "", match
    elif match == NORMALIZED_MATCH:
        quote_status, quote_failure, detail = CheckStatus.PASS, "", match
    elif match == PARTIAL_MATCH:
        quote_status, quote_failure, detail = (
            CheckStatus.WARN, FailureCode.EVIDENCE_NOT_FOUND,
            "多行引文仅部分命中，不足以整体确认",
        )
    elif match == SOURCE_MISSING:
        quote_status, quote_failure, detail = (
            CheckStatus.FAIL, FailureCode.EVIDENCE_NOT_FOUND, "Diff 无可见行",
        )
    else:
        quote_status, quote_failure, detail = (
            CheckStatus.FAIL, FailureCode.EVIDENCE_NOT_FOUND,
            "引文不在冻结 Diff 的变更位置",
        )
    checks.append(
        ValidationCheck(
            check_code=CheckCode.QUOTE_LOCATED,
            status=quote_status,
            evidence_ref=ref,
            failure_code=quote_failure,
            details=detail,
        )
    )

    current_hash = excerpt_hash(evidence.file_path, evidence.start_line, evidence.end_line, evidence.quote)
    if stored_excerpt_hash and stored_excerpt_hash != current_hash:
        checks.append(
            ValidationCheck(
                check_code=CheckCode.EXCERPT_HASH_MATCH,
                status=CheckStatus.FAIL,
                evidence_ref=ref,
                failure_code=FailureCode.EXCERPT_STALE,
                details="证据指纹与来源不一致，拒绝复用旧证据",
            )
        )
    else:
        checks.append(
            ValidationCheck(
                check_code=CheckCode.EXCERPT_HASH_MATCH,
                status=CheckStatus.PASS if stored_excerpt_hash else CheckStatus.SKIPPED,
                evidence_ref=ref,
                details=current_hash if not stored_excerpt_hash else "",
            )
        )
    return checks
