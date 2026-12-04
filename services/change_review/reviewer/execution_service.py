"""Decision Run 生命周期编排（B3-03-05）。

流程：读 Decision Run -> 幂等检查 -> 读**已冻结**快照 -> 认领执行
-> LLM（事务外）-> raw/usage 落库 -> 解析校验 -> 建议落库 -> Run 终结。

事务边界：LLM 网络请求绝不放在 DB 长事务中。
- Tx A  : claim_execution（RUNNING）            -> 提交
- LLM   : 网络调用（无事务）
- Tx B1 : mark_responded + record_reviewer_usage -> 提交（恢复点）
- Parse : 内存解析 + 校验
- Tx B2 : mark_succeeded（PROPOSED 建议）+ Run 计数 -> 提交

恢复：模型成功但 Tx B2 失败 -> 执行行停在 RESPONDED，重试从快照解析落库，
不重新调模型、不重复计费。
"""
from __future__ import annotations

import logging
from typing import Any, Callable

from services.change_review.reviewer import persistence
from services.change_review.reviewer.decision_persistence import (
    get_decision_run,
    update_decision_run,
)
from services.change_review.reviewer.exceptions import (
    ReviewerCallError,
    ReviewerError,
    ResponseParseError,
    ResponseReferenceError,
    ResponseSchemaError,
    FingerprintMismatchError,
)
from services.change_review.reviewer.llm_models import (
    REVIEWER_PROMPT_VERSION,
    ReviewerInput,
    ReviewerOutput,
)
from services.change_review.reviewer.reviewer_engine import execute_reviewer
from services.change_review.reviewer.usage import record_reviewer_usage

logger = logging.getLogger("ipx.change_review.reviewer.execution")

ClientFactory = Callable[[], Any]


def run_reviewer_execution(
    db,
    tenant_id: str,
    decision_run_id: str,
    client_factory: ClientFactory,
    *,
    provider: str = "",
    model_profile_id: str = "",
    prompt_version: str | None = None,
    reviewer_agent_version_id: str | None = None,
) -> dict[str, Any]:
    """执行（或恢复）一个 Decision Run 的 Reviewer LLM 审查。

    返回执行结果摘要；相同输入幂等复用，不重复计费。
    """
    run = get_decision_run(db, tenant_id, decision_run_id)
    if run is None:
        raise ReviewerError(f"Decision Run 不存在：{decision_run_id}")

    reviewer_input = _load_frozen_input(
        db,
        tenant_id,
        run,
        model_profile_id=model_profile_id,
        prompt_version=prompt_version,
        reviewer_agent_version_id=reviewer_agent_version_id,
    )
    request_hash = reviewer_input.request_hash()

    # --- 幂等：同键成功执行直接复用；RESPONDED 走恢复，不调模型 ---
    existing = persistence.find_execution(db, tenant_id, decision_run_id, request_hash)
    if existing is not None and existing["status"] == "SUCCEEDED":
        return {
            "status": "SUCCEEDED",
            "reused": True,
            "executionId": existing["id"],
            "decisions": persistence.get_proposed_decisions(db, tenant_id, decision_run_id),
        }
    if existing is not None and existing["status"] == "RESPONDED":
        return _resume_execution(db, tenant_id, reviewer_input, existing)

    # --- Tx A：认领（含并发与同键不同输入防护） ---
    execution = persistence.claim_execution(
        db, reviewer_input, tenant_id=tenant_id, provider="", model=""
    )
    update_decision_run(db, tenant_id, decision_run_id, status="RUNNING")
    db.commit()

    # --- LLM 调用（事务外） ---
    call = None
    try:
        output, call = execute_reviewer(reviewer_input, client_factory, provider=provider)
    except ReviewerError as error:
        call = getattr(error, "call_record", None) or call
        status = _failure_status(error)
        # 用量一并留痕：模型已返回则记真实 usage；未返回（超时/连接失败）
        # 则记未知用量（price=False，cost_status='unknown'），不虚构 Token。
        usage_id = record_reviewer_usage(
            db,
            tenant_id,
            decision_run_id=decision_run_id,
            execution_run_id=run.execution_run_id,
            execution_id=execution["id"],
            call=call,
            status="error",
        )
        if call is not None:
            persistence.mark_responded(
                db, tenant_id, execution["id"], call=call, usage_record_id=usage_id
            )
        persistence.mark_failed(
            db, tenant_id, execution["id"], status=status, error=str(error), call=call
        )
        update_decision_run(db, tenant_id, decision_run_id, status="FAILED")
        db.commit()
        return {
            "status": status,
            "executionId": execution["id"],
            "error": str(error),
        }

    # --- Tx B1：raw + 真实 usage 落库（恢复点） ---
    usage_id = record_reviewer_usage(
        db,
        tenant_id,
        decision_run_id=decision_run_id,
        execution_run_id=run.execution_run_id,
        execution_id=execution["id"],
        call=call,
        status="ok",
    )
    persistence.mark_responded(
        db, tenant_id, execution["id"], call=call, usage_record_id=usage_id
    )
    db.commit()

    # --- Tx B2：结构化建议落库 ---
    return _persist_output(db, tenant_id, reviewer_input, execution, output, call)


def _resume_execution(
    db,
    tenant_id: str,
    reviewer_input: ReviewerInput,
    execution: dict[str, Any],
) -> dict[str, Any]:
    """恢复 RESPONDED 执行：从已落库 raw response 解析，不重新调模型。"""
    from services.change_review.reviewer.response_parser import parse_reviewer_response

    try:
        output = parse_reviewer_response(
            execution["rawResponse"], reviewer_input=reviewer_input
        )
    except ReviewerError as error:
        persistence.mark_failed(
            db, tenant_id, execution["id"], status="PARSE_FAILED", error=str(error)
        )
        db.commit()
        return {
            "status": "PARSE_FAILED",
            "reused": True,
            "executionId": execution["id"],
            "error": str(error),
        }
    run = get_decision_run(db, tenant_id, reviewer_input.decision_run_id)
    decision_ids = persistence.mark_succeeded(
        db,
        tenant_id,
        execution["id"],
        output=output,
        decisions=output.decisions,
        session_id=reviewer_input.session_id,
    )
    _finalize_run(db, tenant_id, reviewer_input.decision_run_id, output, run)
    db.commit()
    return {
        "status": "SUCCEEDED",
        "reused": True,
        "recovered": True,
        "executionId": execution["id"],
        "decisionIds": decision_ids,
    }


def _persist_output(
    db,
    tenant_id: str,
    reviewer_input: ReviewerInput,
    execution: dict[str, Any],
    output: ReviewerOutput,
    call: Any,
) -> dict[str, Any]:
    run = get_decision_run(db, tenant_id, reviewer_input.decision_run_id)
    try:
        decision_ids = persistence.mark_succeeded(
            db,
            tenant_id,
            execution["id"],
            output=output,
            decisions=output.decisions,
            session_id=reviewer_input.session_id,
        )
        _finalize_run(db, tenant_id, reviewer_input.decision_run_id, output, run)
        db.commit()
    except Exception as error:  # noqa: BLE001 - Tx B2 失败保留 RESPONDED 可恢复
        logger.warning("persisting reviewer output failed: %s", error)
        return {
            "status": "RESPONDED",
            "executionId": execution["id"],
            "recoveryRequired": True,
            "error": str(error),
        }
    return {
        "status": "SUCCEEDED",
        "reused": False,
        "executionId": execution["id"],
        "decisionIds": decision_ids,
    }


def _failure_status(error: ReviewerError) -> str:
    """非法输出处理矩阵 -> 执行行终态。"""
    if isinstance(error, ResponseParseError):
        return "PARSE_FAILED"
    if isinstance(error, (ResponseSchemaError, ResponseReferenceError, FingerprintMismatchError)):
        return "INVALID_OUTPUT"
    if isinstance(error, ReviewerCallError) and "timeout" in str(error).lower():
        return "TIMEOUT"
    return "FAILED"


def _finalize_run(
    db,
    tenant_id: str,
    decision_run_id: str,
    output: ReviewerOutput,
    run: Any,
) -> None:
    counts = {"CONFIRMED": 0, "REJECTED": 0, "NEEDS_HUMAN": 0}
    for item in output.decisions:
        if item.verdict in counts:
            counts[item.verdict] += 1
    update_decision_run(
        db,
        tenant_id,
        decision_run_id,
        status="SUCCEEDED",
        total_findings=len(output.decisions),
        confirmed_count=counts["CONFIRMED"],
        rejected_count=counts["REJECTED"],
        needs_human_count=counts["NEEDS_HUMAN"],
    )


def _load_frozen_input(
    db,
    tenant_id: str,
    run: Any,
    *,
    model_profile_id: str,
    prompt_version: str | None,
    reviewer_agent_version_id: str | None,
) -> ReviewerInput:
    """读取已持久化的快照（禁止重新执行 build_reviewer_context）。"""
    from services.change_review.reviewer.context_builder import decode_stored_snapshot

    row = db.execute(
        "SELECT context_snapshot, context_fingerprint FROM change_review_decision_runs "
        "WHERE tenant_id=? AND id=?",
        (tenant_id, run.id),
    ).fetchone()
    snapshot = decode_stored_snapshot(row["context_snapshot"] if row else {})
    fingerprint = str(row["context_fingerprint"] or "") if row else ""
    if not snapshot or not fingerprint:
        raise ReviewerError("Decision Run 缺少已冻结的上下文快照，请先执行 Context Builder")
    return ReviewerInput(
        decision_run_id=run.id,
        session_id=run.session_id,
        context_fingerprint=fingerprint,
        context_snapshot=snapshot,
        reviewer_agent_version_id=reviewer_agent_version_id or run.reviewer_agent_version_id,
        model_profile_id=model_profile_id,
        prompt_version=prompt_version or REVIEWER_PROMPT_VERSION,
    )
