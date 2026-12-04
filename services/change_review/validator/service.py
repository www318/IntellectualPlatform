"""Validator 服务入口（B3-05-08 主流程接线）。

``run_decision_validation`` 是确定性验证的唯一入口：
PROPOSED + 冲突裁决 + 人工历史 -> VALIDATED / REJECTED / NEEDS_HUMAN。

验证时机控制（不阻塞无冲突 Finding）：
- 无冲突、证据完整的 Finding 可独立验证；
- 涉及未完成冲突裁决的 Finding 必须等待（Conflict Group 为单位，
  引擎内以 WARN「尚无裁决」-> NEEDS_HUMAN 实现）；
- 人工裁决后可重新执行验证（新动作 -> 新 input_fingerprint -> 新运行）。

本层不调用 LLM（B3-05 全程确定性），事务边界见 persistence 模块。
"""
from __future__ import annotations

import logging
from typing import Any

from services.change_review.validator.validation_engine import run_validation

logger = logging.getLogger("ipx.change_review.validator.service")


def run_decision_validation(
    db,
    tenant_id: str,
    session_id: str,
    decision_id: str,
    *,
    validator_version: str | None = None,
) -> dict[str, Any]:
    """验证一条 PROPOSED 裁决并按需追加 VALIDATED。

    幂等：同输入复用；输入指纹变化（人工追加动作等）产生新验证运行。
    """
    kwargs = {}
    if validator_version:
        kwargs["validator_version"] = validator_version
    return run_validation(db, tenant_id, session_id, decision_id, **kwargs)


def run_session_validations(
    db,
    tenant_id: str,
    session_id: str,
    *,
    decision_run_id: str | None = None,
    limit: int = 500,
) -> dict[str, Any]:
    """批量验证一个会话的 PROPOSED 裁决（按 sequence 顺序）。

    返回逐条结果与计数；单条失败不影响其余（各自独立运行）。
    """
    sql = (
        "SELECT id FROM change_review_decisions "
        "WHERE tenant_id=? AND session_id=? AND stage='PROPOSED'"
    )
    params: list[Any] = [tenant_id, session_id]
    if decision_run_id:
        sql += " AND decision_run_id=?"
        params.append(decision_run_id)
    sql += " ORDER BY sequence LIMIT ?"
    params.append(limit)
    rows = db.execute(sql, tuple(params)).fetchall()

    results = []
    counts = {"VALIDATED": 0, "REJECTED": 0, "NEEDS_HUMAN": 0, "FAILED": 0}
    for row in rows:
        try:
            outcome = run_validation(db, tenant_id, session_id, str(row["id"]))
        except Exception as error:  # noqa: BLE001 - 单条失败不阻塞整批
            logger.warning("validation failed for decision %s: %s", row["id"], error)
            outcome = {"status": "FAILED", "result": None, "error": str(error)}
        results.append({"decisionId": str(row["id"]), **outcome})
        counts[outcome.get("result") or "FAILED"] = counts.get(outcome.get("result") or "FAILED", 0) + 1
    return {"results": results, "counts": counts, "total": len(results)}
