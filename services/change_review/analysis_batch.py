"""Analysis Batch（Reviewer 决策批次）编排。

一个 Session 的多 Agent 审查只产出 Finding 与冲突分组；把 Finding 变成
Decision 必须经过 B3-02/B3-03 的 Reviewer 管线：

    冻结上下文快照 -> 幂等 Decision Run -> Reviewer LLM -> PROPOSED 决策

本模块只做编排，不重复实现已有能力：
- 快照构建/冻结：``reviewer.context_builder``
- Decision Run 幂等创建：``reviewer.decision_persistence.create_decision_run``
- Reviewer 执行与恢复：``reviewer.execution_service.run_reviewer_execution``
- 冲突确定性裁决：``conflict_resolution.resolver.resolve_session_conflicts``

幂等键：``input_fingerprint``（冻结输入内容，不含 run id）+
``configuration_hash``（模型/提示词/预算）。同一输入重复启动复用同一个
Decision Run，不会因为重复点击产生第二个批次，也不会重复计费。
"""
from __future__ import annotations

import hashlib
import json
from typing import Any, Callable

from services.api.execution_events import append_run_event
from services.change_review.reviewer import persistence as reviewer_persistence
from services.change_review.reviewer.context_builder import (
    build_reviewer_context,
    persist_context_snapshot,
)
from services.change_review.reviewer.context_fingerprint import fingerprint_payload
from services.change_review.reviewer.context_serializer import snapshot_payload
from services.change_review.reviewer.decision_persistence import (
    create_decision_run,
    get_decision_run,
)
from services.change_review.reviewer.exceptions import ReviewerError
from services.change_review.reviewer.execution_service import run_reviewer_execution
from services.change_review.reviewer.llm_models import REVIEWER_PROMPT_VERSION

ClientFactory = Callable[[], Any]


class AnalysisBatchError(ValueError):
    """批次输入非法（会话不存在、快照不可冻结等）。"""


def _provider_for_profile(db, tenant_id: str, profile_id: str) -> str:
    if not profile_id:
        return ""
    try:
        row = db.execute(
            "SELECT v.name AS provider FROM model_profiles p "
            "JOIN model_providers v ON v.id=p.provider_id AND v.tenant_id=p.tenant_id "
            "WHERE p.id=? AND p.tenant_id=?",
            (profile_id, tenant_id),
        ).fetchone()
    except Exception:  # noqa: BLE001 - 目录不可用时按未定价处理，不阻断审查
        return ""
    return str(row["provider"]) if row and row.get("provider") else ""


def _configuration_hash(
    *,
    model_profile_id: str,
    prompt_version: str,
    budget_tokens: int | None,
    reviewer_agent_version_id: str | None,
) -> str:
    payload = {
        "modelProfileId": model_profile_id or "",
        "promptVersion": prompt_version,
        "budgetTokens": int(budget_tokens or 0),
        "reviewerAgentVersionId": reviewer_agent_version_id or "",
    }
    return hashlib.sha256(
        json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")
    ).hexdigest()


def _session_row(db, tenant_id: str, session_id: str) -> dict[str, Any]:
    row = db.execute(
        "SELECT id, root_run_id, status FROM change_review_sessions "
        "WHERE tenant_id=? AND id=?",
        (tenant_id, session_id),
    ).fetchone()
    if row is None:
        raise AnalysisBatchError("审查会话不存在")
    return dict(row)


def create_analysis_batch(
    db,
    *,
    tenant_id: str,
    session_id: str,
    model_profile_id: str = "",
    reviewer_agent_version_id: str | None = None,
    budget_tokens: int | None = None,
    prompt_version: str | None = None,
) -> dict[str, Any]:
    """冻结本轮 Reviewer 输入并创建（或复用）一个 Decision Run。

    幂等：同一份冻结输入 + 同一配置只会有一个 Decision Run；重复调用返回
    ``created=False`` 与既有 Run，快照不会二次写入。
    """
    session = _session_row(db, tenant_id, session_id)
    version = prompt_version or REVIEWER_PROMPT_VERSION

    # 先在不落库的情况下构建上下文，得到与 run id 无关的输入指纹；
    # 指纹进入幂等键，因此必须在创建 Run 之前算出来。
    context = build_reviewer_context(
        db, tenant_id, session_id, decision_run_id="", budget=budget_tokens, persist=False
    )
    payload = snapshot_payload(context)
    payload["decisionRunId"] = ""
    input_fingerprint = fingerprint_payload(payload)
    configuration_hash = _configuration_hash(
        model_profile_id=model_profile_id,
        prompt_version=version,
        budget_tokens=budget_tokens,
        reviewer_agent_version_id=reviewer_agent_version_id,
    )

    run, created = create_decision_run(
        db,
        tenant_id=tenant_id,
        session_id=session_id,
        input_fingerprint=input_fingerprint,
        configuration_hash=configuration_hash,
        reviewer_agent_version_id=reviewer_agent_version_id,
        execution_run_id=str(session["root_run_id"]) if session.get("root_run_id") else None,
        status="QUEUED",
    )
    context.decision_run_id = run.id
    fingerprint = persist_context_snapshot(db, tenant_id, run.id, context)
    db.commit()
    return {
        "decisionRunId": run.id,
        "sessionId": session_id,
        "status": run.status,
        "created": created,
        "contextFingerprint": fingerprint,
        "inputFingerprint": input_fingerprint,
        "configurationHash": configuration_hash,
        "promptVersion": version,
        "findings": len(context.findings),
        "conflicts": len(context.conflicts),
        "omittedFindings": len(context.omitted_findings),
        "estimatedTokens": context.estimated_tokens,
        "budgetLimitTokens": context.budget_limit_tokens,
    }


def execute_analysis_batch(
    db,
    *,
    tenant_id: str,
    session_id: str,
    decision_run_id: str,
    client_factory: ClientFactory,
    model_profile_id: str = "",
    provider: str = "",
) -> dict[str, Any]:
    """执行（或恢复）一个 Decision Run 的 Reviewer 调用。

    幂等与计费安全由 ``run_reviewer_execution`` 保证：同键成功执行直接复用，
    RESPONDED 走恢复路径不重复调模型。执行进度写入会话 root run 的事件流，
    因此 ``GET .../sessions/{sid}/events`` 能实时看到批次开始与结束。
    """
    session = _session_row(db, tenant_id, session_id)
    run = get_decision_run(db, tenant_id, decision_run_id)
    if run is None or str(run.session_id) != session_id:
        raise AnalysisBatchError("Decision Run 不存在或不属于该会话")

    root_run_id = str(session.get("root_run_id") or "")
    if root_run_id:
        append_run_event(
            tenant_id,
            root_run_id,
            {
                "type": "team_task_started",
                "task_key": f"reviewer:{decision_run_id}",
                "title": "Reviewer 决策批次",
                "child_run_id": decision_run_id,
            },
            kind="workflow",
        )
    try:
        result = run_reviewer_execution(
            db,
            tenant_id,
            decision_run_id,
            client_factory,
            provider=provider or _provider_for_profile(db, tenant_id, model_profile_id),
            model_profile_id=model_profile_id,
            prompt_version=None,
            reviewer_agent_version_id=run.reviewer_agent_version_id,
        )
    except ReviewerError as error:
        if root_run_id:
            append_run_event(
                tenant_id,
                root_run_id,
                {
                    "type": "team_task_finished",
                    "task_key": f"reviewer:{decision_run_id}",
                    "status": "failed",
                    "child_run_id": decision_run_id,
                    "error": str(error)[:1000],
                },
                kind="workflow",
            )
        raise
    if root_run_id:
        append_run_event(
            tenant_id,
            root_run_id,
            {
                "type": "team_task_finished",
                "task_key": f"reviewer:{decision_run_id}",
                "status": "succeeded" if result.get("status") == "SUCCEEDED" else "failed",
                "child_run_id": decision_run_id,
            },
            kind="workflow",
        )
    return {
        "decisionRunId": decision_run_id,
        "sessionId": session_id,
        **result,
        "decisions": reviewer_persistence.get_proposed_decisions(
            db, tenant_id, decision_run_id
        ),
    }


def resolve_batch_conflicts(
    db,
    *,
    tenant_id: str,
    session_id: str,
    decision_run_id: str,
) -> dict[str, Any]:
    """对一个 Decision Run 的全部冲突组执行确定性裁决（追加式、同输入幂等）。"""
    from services.change_review.conflict_resolution.resolver import (
        ConflictResolutionError,
        resolve_session_conflicts,
    )

    _session_row(db, tenant_id, session_id)
    run = get_decision_run(db, tenant_id, decision_run_id)
    if run is None or str(run.session_id) != session_id:
        raise AnalysisBatchError("Decision Run 不存在或不属于该会话")
    try:
        result = resolve_session_conflicts(db, tenant_id, session_id, decision_run_id)
    except ConflictResolutionError as error:
        raise AnalysisBatchError(str(error)) from None
    db.commit()
    return {"decisionRunId": decision_run_id, "sessionId": session_id, **result}
