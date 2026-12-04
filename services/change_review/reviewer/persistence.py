"""Reviewer LLM 执行持久化（B3-03-05）。

对应 V110 两张增量存储：
- ``change_review_reviewer_executions`` —— 一次模型调用一行审计（幂等、
  脱敏 raw response、parsed output、真实 usage、错误）；
- ``change_review_decisions.stage='PROPOSED'`` —— 模型裁决建议，追加式，
  不是最终裁决（VALIDATED 由 B3-05 写入）。

幂等语义（对应 tests 中的场景表）：
- 相同输入重复执行      -> 复用原执行记录（返回 SUCCEEDED 行）；
- 同一幂等键不同输入    -> ExecutionConflict 拒绝；
- 模型成功、持久化失败  -> 执行行停在 RESPONDED，可恢复，不重复计费；
- 模型失败              -> FAILED/TIMEOUT 行保留失败状态与用量状态；
- 同一 Run 并发执行      -> 部分唯一索引只允许一个 RUNNING/RESPONDED。
"""
from __future__ import annotations

import hashlib
import json
import uuid
from datetime import UTC, datetime
from typing import Any

from services.api.database import is_integrity_error
from services.change_review.reviewer.exceptions import ExecutionConflict
from services.change_review.reviewer.llm_models import (
    ReviewerCallRecord,
    ReviewerFindingDecision,
    ReviewerInput,
    ReviewerOutput,
)

#: 未终结状态：同 Run 只允许一个。
ACTIVE_STATUSES = ("RUNNING", "RESPONDED")
TERMINAL_STATUSES = ("SUCCEEDED", "PARSE_FAILED", "INVALID_OUTPUT", "FAILED", "TIMEOUT")


def _stamp(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, str):
        return value
    return value.astimezone(UTC).isoformat().replace("+00:00", "Z")


def response_hash(raw_response: str) -> str:
    return hashlib.sha256((raw_response or "").encode("utf-8")).hexdigest()


def _execution_from_row(row) -> dict[str, Any]:
    parsed = row["parsed_output"]
    if isinstance(parsed, str) and parsed:
        try:
            parsed = json.loads(parsed)
        except json.JSONDecodeError:
            parsed = {}
    return {
        "id": str(row["id"]),
        "decisionRunId": str(row["decision_run_id"]),
        "sessionId": str(row["session_id"]),
        "attempt": int(row["attempt"] or 1),
        "requestHash": row["request_hash"],
        "status": row["status"],
        "provider": row["provider"],
        "model": row["model"],
        "contextFingerprint": row["context_fingerprint"],
        "reviewerAgentVersionId": str(row["reviewer_agent_version_id"])
        if row["reviewer_agent_version_id"]
        else None,
        "modelProfileId": str(row["model_profile_id"]) if row["model_profile_id"] else None,
        "promptVersion": row["prompt_version"],
        "rawResponse": row["raw_response"],
        "responseHash": row["response_hash"],
        "parsedOutput": parsed if isinstance(parsed, dict) else {},
        "promptTokens": int(row["prompt_tokens"] or 0),
        "completionTokens": int(row["completion_tokens"] or 0),
        "cachedInputTokens": int(row["cached_input_tokens"] or 0),
        "reasoningTokens": int(row["reasoning_tokens"] or 0),
        "cacheWriteTokens": int(row["cache_write_tokens"] or 0),
        "latencyMs": int(row["latency_ms"] or 0),
        "usageRecordId": str(row["usage_record_id"]) if row["usage_record_id"] else None,
        "costUsd": float(row["cost_usd"] or 0),
        "error": row["error"] or "",
        "startedAt": _stamp(row["started_at"]),
        "completedAt": _stamp(row["completed_at"]),
        "createdAt": _stamp(row["created_at"]),
    }


def find_execution(
    db,
    tenant_id: str,
    decision_run_id: str,
    request_hash: str,
) -> dict[str, Any] | None:
    """按幂等键查找可复用的执行记录（SUCCEEDED 优先，其次 RESPONDED）。"""
    row = db.execute(
        "SELECT * FROM change_review_reviewer_executions "
        "WHERE tenant_id=? AND decision_run_id=? AND request_hash=? "
        "ORDER BY CASE status WHEN 'SUCCEEDED' THEN 0 WHEN 'RESPONDED' THEN 1 ELSE 2 END, "
        "created_at DESC LIMIT 1",
        (tenant_id, decision_run_id, request_hash),
    ).fetchone()
    return _execution_from_row(row) if row else None


def find_active_execution(
    db,
    tenant_id: str,
    decision_run_id: str,
) -> dict[str, Any] | None:
    row = db.execute(
        "SELECT * FROM change_review_reviewer_executions "
        "WHERE tenant_id=? AND decision_run_id=? AND status IN ('RUNNING','RESPONDED') "
        "ORDER BY created_at DESC LIMIT 1",
        (tenant_id, decision_run_id),
    ).fetchone()
    return _execution_from_row(row) if row else None


def claim_execution(
    db,
    reviewer_input: ReviewerInput,
    *,
    tenant_id: str,
    provider: str = "",
    model: str = "",
) -> dict[str, Any]:
    """Transaction A：登记一次执行（RUNNING）。

    幂等裁决：
    - 同键 SUCCEEDED -> ExecutionConflict 由上层短路（应先 find_execution 复用）；
    - 同 Run 活跃行（RUNNING/RESPONDED）但 request_hash 不同 -> 拒绝
      （同一 Run 不允许静默换 Prompt/Model 重跑）；
    - 同 Run 活跃行且 request_hash 相同 -> 上层走恢复路径，不新建；
    - 并发插入被部分唯一索引拦下 -> IntegrityError 转 ExecutionConflict。
    """
    request_hash = reviewer_input.request_hash()
    # 幂等键 = decision_run_id；同键不同输入（换 Prompt/Model/快照）一律拒绝，
    # 无论既有执行处于什么状态——这属于 bug 或越权重跑，不是重试。
    prior = db.execute(
        "SELECT request_hash FROM change_review_reviewer_executions "
        "WHERE tenant_id=? AND decision_run_id=?",
        (tenant_id, reviewer_input.decision_run_id),
    ).fetchall()
    for row in prior:
        if row["request_hash"] != request_hash:
            raise ExecutionConflict(
                "同一 Decision Run 已有不同输入的执行记录，拒绝复用；"
                "换 Prompt/Model 请创建新 Decision Run"
            )
    active = find_active_execution(db, tenant_id, reviewer_input.decision_run_id)
    if active is not None:
        raise ExecutionConflict("同一 Decision Run 已有进行中的执行（可恢复，不应重复认领）")

    execution_id = str(uuid.uuid4())
    now = datetime.now(UTC)
    try:
        db.execute("SAVEPOINT reviewer_exec_insert")
        row = db.execute(
            "INSERT INTO change_review_reviewer_executions("
            "id,tenant_id,decision_run_id,session_id,attempt,request_hash,status,"
            "provider,model,context_fingerprint,reviewer_agent_version_id,"
            "model_profile_id,prompt_version,started_at"
            ") VALUES(?,?,?,?,?,?, 'RUNNING', ?,?,?,?,?,?,?) RETURNING *",
            (
                execution_id,
                tenant_id,
                reviewer_input.decision_run_id,
                reviewer_input.session_id,
                _next_attempt(db, tenant_id, reviewer_input.decision_run_id),
                request_hash,
                provider,
                model,
                reviewer_input.context_fingerprint,
                reviewer_input.reviewer_agent_version_id,
                reviewer_input.model_profile_id or None,
                reviewer_input.prompt_version,
                now,
            ),
        ).fetchone()
        db.execute("RELEASE SAVEPOINT reviewer_exec_insert")
    except Exception as error:  # noqa: BLE001 - 并发认领统一转冲突
        db.execute("ROLLBACK TO SAVEPOINT reviewer_exec_insert")
        if is_integrity_error(error):
            raise ExecutionConflict("同一 Decision Run 并发执行冲突") from error
        raise
    return _execution_from_row(row)


def _next_attempt(db, tenant_id: str, decision_run_id: str) -> int:
    row = db.execute(
        "SELECT COALESCE(MAX(attempt), 0) + 1 AS next "
        "FROM change_review_reviewer_executions "
        "WHERE tenant_id=? AND decision_run_id=?",
        (tenant_id, decision_run_id),
    ).fetchone()
    return int(row["next"] or 1)


def mark_responded(
    db,
    tenant_id: str,
    execution_id: str,
    *,
    call: ReviewerCallRecord,
    usage_record_id: str | None = None,
    cost_usd: float = 0.0,
) -> None:
    """Tx B1：模型已返回——raw/token/usage 先落库（恢复点），再解析。"""
    db.execute(
        "UPDATE change_review_reviewer_executions SET "
        "status='RESPONDED', raw_response=?, response_hash=?, "
        "prompt_tokens=?, completion_tokens=?, cached_input_tokens=?, "
        "reasoning_tokens=?, cache_write_tokens=?, latency_ms=?, "
        "provider=?, model=?, usage_record_id=?, cost_usd=? "
        "WHERE tenant_id=? AND id=? AND status='RUNNING'",
        (
            call.raw_response,
            response_hash(call.raw_response),
            call.prompt_tokens,
            call.completion_tokens,
            call.cached_input_tokens,
            call.reasoning_tokens,
            call.cache_write_tokens,
            call.latency_ms,
            call.provider,
            call.model,
            usage_record_id,
            cost_usd,
            tenant_id,
            execution_id,
        ),
    )


def mark_succeeded(
    db,
    tenant_id: str,
    execution_id: str,
    *,
    output: ReviewerOutput,
    decisions: list[ReviewerFindingDecision],
    session_id: str,
) -> list[str]:
    """Tx B2：结构化建议落库（PROPOSED），执行行终结为 SUCCEEDED。

    返回建议行 id 列表。同一执行重复调用幂等（唯一索引兜底）。
    """
    decision_ids: list[str] = []
    for item in decisions:
        decision_id = str(uuid.uuid4())
        db.execute(
            "INSERT INTO change_review_decisions("
            "id,tenant_id,session_id,decision_run_id,finding_id,decision,"
            "confidence,reasoning_summary,stage,reviewer_execution_id"
            ") SELECT ?,?,?,?,?,?,?,?,?,? "
            "WHERE NOT EXISTS ("
            "  SELECT 1 FROM change_review_decisions "
            "  WHERE tenant_id=? AND reviewer_execution_id=? AND finding_id=?"
            ")",
            (
                decision_id,
                tenant_id,
                session_id,
                _run_id_of(db, tenant_id, execution_id),
                item.finding_id,
                item.verdict,
                item.confidence,
                item.rationale[:2000],
                "PROPOSED",
                execution_id,
                tenant_id,
                execution_id,
                item.finding_id,
            ),
        )
        decision_ids.append(decision_id)
    db.execute(
        "UPDATE change_review_reviewer_executions SET "
        "status='SUCCEEDED', parsed_output=?, completed_at=now() "
        "WHERE tenant_id=? AND id=?",
        (output.as_dict(), tenant_id, execution_id),
    )
    return decision_ids


def mark_failed(
    db,
    tenant_id: str,
    execution_id: str,
    *,
    status: str = "FAILED",
    error: str = "",
    call: ReviewerCallRecord | None = None,
) -> None:
    """终结一次失败执行；若已有调用留痕，一并保留（审计要求）。"""
    if call is not None:
        db.execute(
            "UPDATE change_review_reviewer_executions SET "
            "status=?, error=?, raw_response=?, response_hash=?, "
            "prompt_tokens=?, completion_tokens=?, cached_input_tokens=?, "
            "reasoning_tokens=?, cache_write_tokens=?, latency_ms=?, "
            "provider=?, model=?, completed_at=now() "
            "WHERE tenant_id=? AND id=?",
            (
                status,
                (error or "")[:2000],
                call.raw_response,
                response_hash(call.raw_response),
                call.prompt_tokens,
                call.completion_tokens,
                call.cached_input_tokens,
                call.reasoning_tokens,
                call.cache_write_tokens,
                call.latency_ms,
                call.provider,
                call.model,
                tenant_id,
                execution_id,
            ),
        )
    else:
        db.execute(
            "UPDATE change_review_reviewer_executions SET status=?, error=?, completed_at=now() "
            "WHERE tenant_id=? AND id=?",
            (status, (error or "")[:2000], tenant_id, execution_id),
        )


def _run_id_of(db, tenant_id: str, execution_id: str) -> str:
    row = db.execute(
        "SELECT decision_run_id FROM change_review_reviewer_executions "
        "WHERE tenant_id=? AND id=?",
        (tenant_id, execution_id),
    ).fetchone()
    return str(row["decision_run_id"]) if row else ""


def get_proposed_decisions(
    db,
    tenant_id: str,
    decision_run_id: str,
) -> list[dict[str, Any]]:
    """读取某 Decision Run 的全部 PROPOSED 建议（按 sequence 排序）。"""
    rows = db.execute(
        "SELECT id, finding_id, decision, confidence, reasoning_summary, sequence "
        "FROM change_review_decisions "
        "WHERE tenant_id=? AND decision_run_id=? AND stage='PROPOSED' "
        "ORDER BY sequence",
        (tenant_id, decision_run_id),
    ).fetchall()
    return [
        {
            "id": str(row["id"]),
            "findingId": str(row["finding_id"]),
            "verdict": row["decision"],
            "confidence": float(row["confidence"]) if row["confidence"] is not None else None,
            "rationale": row["reasoning_summary"] or "",
            "sequence": int(row["sequence"] or 0),
        }
        for row in rows
    ]
