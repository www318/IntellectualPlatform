"""Reviewer 输入上下文主流程（B3-02-09）。

管线：装载并逐资源校验属主 → Finding 结构归一化 → 冲突组展开 → 证据链定位
→ Diff 摘录 → 确定性优先级 + Token 预算 → 不可变快照 + 内容指纹 → 一次性
写入 Decision Run（写入后不可改写，内容变化必须走新 Run）。

本层不做：Reviewer LLM 调用、冲突语义裁决、Decision 校验、成本结算。
"""
from __future__ import annotations

import json
from typing import Any

from services.api.database import is_integrity_error
from services.change_review.reviewer.context_budget import apply_budget
from services.change_review.reviewer.context_fingerprint import context_fingerprint
from services.change_review.reviewer.context_normalizer import (
    attach_conflicts,
    link_evidence,
    normalize_findings,
)
from services.change_review.reviewer.context_serializer import (
    canonical_json,
    snapshot_payload,
)
from services.change_review.reviewer.context_sources import (
    ContextAccess,
    ContextAccessError,
    load_agents,
    load_conflict_groups,
    load_diff_excerpts,
    load_diff_snapshot,
    load_findings,
    load_session,
)
from services.change_review.reviewer.models import ReviewerContext


def build_reviewer_context(
    db,
    tenant_id: str,
    session_id: str,
    decision_run_id: str,
    budget: int | None = None,
    *,
    persist: bool = True,
) -> ReviewerContext:
    """构建一次 Reviewer 输入上下文；``budget`` 为 Token 上限（None 不裁剪）。"""
    access = ContextAccess(tenant_id=tenant_id, session_id=session_id)
    session = load_session(db, access)
    agents = load_agents(db, access)
    findings = load_findings(db, access)
    conflicts = load_conflict_groups(db, access)
    snapshot = load_diff_snapshot(db, access)

    normalize_findings(findings)
    diff_excerpts, excerpt_index = load_diff_excerpts(snapshot, findings)
    link_evidence(findings, snapshot, excerpt_index)
    attach_conflicts(findings, conflicts)

    context = ReviewerContext(
        session_id=session_id,
        decision_run_id=decision_run_id,
        digest_id=session["digestId"],
        findings=findings,
        conflicts=conflicts,
        agents=agents,
        diff_excerpts=diff_excerpts,
    )
    if budget is not None:
        apply_budget(context, budget_tokens=budget)
    else:
        # 无预算约束也计算估算值供展示；不产生省略记录。
        apply_budget(context, budget_tokens=0)

    if persist:
        persist_context_snapshot(db, tenant_id, decision_run_id, context)
    return context


def persist_context_snapshot(
    db,
    tenant_id: str,
    decision_run_id: str,
    context: ReviewerContext,
) -> str:
    """把快照一次性写入 Decision Run；已写入且内容不同则拒绝（快照不可变）。

    返回内容指纹。相同指纹重复写入幂等成功。
    """
    payload = snapshot_payload(context)
    fingerprint = context_fingerprint(context)
    row = db.execute(
        "SELECT id, session_id, context_fingerprint FROM change_review_decision_runs "
        "WHERE tenant_id=? AND id=?",
        (tenant_id, decision_run_id),
    ).fetchone()
    if row is None:
        raise ContextAccessError("DecisionRun 不存在")
    if str(row["session_id"]) != context.session_id:
        raise ContextAccessError("DecisionRun 不属于当前会话")
    existing = str(row["context_fingerprint"] or "")
    if existing and existing != fingerprint:
        raise ContextAccessError("上下文快照已冻结，内容变化必须创建新 DecisionRun")
    if existing == fingerprint:
        return fingerprint
    try:
        db.execute(
            "UPDATE change_review_decision_runs SET context_snapshot=?, "
            "context_fingerprint=? WHERE tenant_id=? AND id=? AND context_fingerprint=''",
            (payload, fingerprint, tenant_id, decision_run_id),
        )
    except Exception as error:  # noqa: BLE001 - 唯一约束/并发写入都归为快照冻结
        if is_integrity_error(error):
            raise ContextAccessError("上下文快照并发写入冲突") from error
        raise
    return fingerprint


def context_snapshot_json(context: ReviewerContext) -> str:
    """规范 JSON 快照文本（脱敏后、键序稳定），供审计与调试输出。"""
    return canonical_json(snapshot_payload(context))


def context_payload(context: ReviewerContext) -> dict[str, Any]:
    return snapshot_payload(context)


def decode_stored_snapshot(raw: Any) -> dict[str, Any]:
    """读取持久化快照（JSONB 列可能已反序列化，也可能仍是文本）。"""
    if isinstance(raw, dict):
        return raw
    if isinstance(raw, str) and raw:
        try:
            parsed = json.loads(raw)
        except json.JSONDecodeError:
            return {}
        return parsed if isinstance(parsed, dict) else {}
    return {}
