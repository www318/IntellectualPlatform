"""Persist Agent execution events before they are broadcast.

The workbench may close, the SSE connection may drop, and the API replica that
started a stream may be replaced. None of those may lose the execution record,
so every event is written to ``run_events`` with a per-run sequence first. The
SSE endpoint replays from ``(run_id, sequence)`` instead of relying on an
in-process queue.

Event types follow ``contracts/json-schema/execution-run-event.v1.schema.json``.
Token-level ``delta`` events are deliberately not persisted: they are UI
progress, not execution history.
"""
from __future__ import annotations

import hashlib
import logging
import secrets
import uuid
from typing import Any

from services.api.database import connect

logger = logging.getLogger("ipx.execution_events")

RUN_KIND = "agent"
RUN_KINDS = {"agent", "workflow", "team", "collaboration", "autonomy"}
TERMINAL = {"succeeded", "failed", "cancelled"}
PERSISTED = {
    "run", "plan", "replan", "planner", "step_started", "step_finished", "answer", "done", "error",
    # Agent questions pause a run; both the question and the answer belong to
    # its replayable timeline.
    "question", "question_answered",
    # External Harness events use the same store so their timeline is
    # replayable even when the process died with the stream.
    "message", "tool_call_started", "tool_call_finished", "usage", "harness_started",
    # Team runs reuse the same event store instead of adding another table.
    "team_started", "team_task_started", "team_task_finished", "team_done",
    # BRT-13：修复闭环在源 QA run 时间线上的回链事件（只读元数据）。
    "fix_loop_started",
    # External guidance retrieval is part of the run's explanatory timeline;
    # only metadata is stored, never guide bodies.
    "guidance.trigger", "guidance.search", "guidance.retrieve", "guidance.verify",
    "guidance.error",
    # 规则层路由与编码步骤的可视化事件：即使 SSE 断开，刷新后也能重建。
    "route_hint", "step_diff", "step_verification", "verification_candidates",
    # 恢复动作也是执行历史：重试、重新观察与「结果未知」必须能离线重建，
    # 否则时间线只在 SSE 在线时才显示，刷新即丢失。
    "step_recovery",
    # 上下文账单：来源、估算 token 与省略条数，用于回答「模型为什么没看到某条规范」。
    "context.bill",
    # 调用级上下文快照摘要：每次真实模型调用的预算、估算与纳入/省略条数。
    # 正文留在 context_snapshots，事件里只有元信息。
    "context.snapshot",
    # 能力解析快照：实际采用的技能版本与工具状态，刷新后仍可解释。
    "capabilities_resolved", "skill_selection_resolved",
    # 外部 Harness 工具越界审计（G18）与 ACP 权限桥记录（G20）。
    "tool_call.out_of_policy", "acp_permission_request",
    # 知识库检索失败：只保留阶段与异常类型，供运行详情区分失败来源。
    "knowledge.error",
}

#: 对外方案命名 → 现行事件名（G24 映射层）。方案宣称 ``capability.resolve.*`` /
#: ``skill.selected`` / ``tool.invocation.*``，现行事件全集更全，故保留现状、
#: 只做别名翻译：对外文档或集成方用方案名查询时经此表换成现行名。
CAPABILITY_EVENT_ALIASES = {
    "capability.resolve.requested": "skill_selection_resolved",
    "capability.resolve.completed": "capabilities_resolved",
    "skill.selected": "skill_selection_resolved",
    "tool.invocation.started": "execution.tool.started",
    "tool.invocation.succeeded": "execution.tool.succeeded",
    "tool.invocation.failed": "execution.tool.failed",
    "tool.invocation.out_of_policy": "execution.tool.out_of_policy",
    "run.lifecycle.queued": "execution.run.queued",
    "run.lifecycle.succeeded": "execution.run.succeeded",
    "run.lifecycle.failed": "execution.run.failed",
}


def capability_event_alias(name: str) -> str:
    """把方案事件名翻译成现行事件名；现行名原样返回。"""
    return CAPABILITY_EVENT_ALIASES.get(name, name)


#: Internal run/step status -> the status exposed by the execution event API.
_STATUS = {
    "queued": "queued",
    "pending": "queued",
    "running": "running",
    "waiting_approval": "waiting_approval",
    "waiting_input": "waiting_input",
    "completed": "succeeded",
    "succeeded": "succeeded",
    "failed": "failed",
    "dispatch_failed": "failed",
    "partial": "failed",
    "budget_exceeded": "failed",
    "cancelled": "cancelled",
    "skipped": "skipped",
    # 结果未知不是失败：它可以被对账解除，也可能其实已经成功。
    "uncertain": "uncertain",
}


def execution_status(value: Any) -> str:
    return _STATUS.get(str(value or "").strip().lower(), "running")


def _done_type(status: str) -> str:
    return {
        "queued": "execution.run.queued",
        "running": "execution.run.started",
        "waiting_approval": "execution.run.waiting_approval",
        "waiting_input": "execution.run.waiting_input",
        "succeeded": "execution.run.succeeded",
        "failed": "execution.run.failed",
        "cancelled": "execution.run.cancelled",
    }.get(status, "execution.run.started")


def _team_done_type(status: str) -> str:
    """Final team event: collapse every outcome to a terminal type so a team
    run always reaches a settled index status."""
    return {
        "succeeded": "execution.team.succeeded",
        "failed": "execution.team.failed",
        "cancelled": "execution.team.cancelled",
    }.get(status, "execution.team.failed")


def map_event(
    event: dict[str, Any], run_id: str, sequence: int, run_kind: str = RUN_KIND,
) -> tuple[str, str, str | None, dict[str, Any]] | None:
    """Translate the runtime's internal event into an execution event.

    Returns ``(event_type, payload_status, index_status, payload)``. The
    payload status describes the step for step events; only run-level events
    change the status of ``execution_runs`` (``index_status``).
    """
    kind = str(event.get("type") or "")
    attributes: dict[str, Any] = {}
    status = "running"
    index_status: str | None = None

    if kind == "run":
        status = execution_status(event.get("status"))
        index_status = status
        event_type = _done_type(status)
        for key in ("conversation_id", "agent_id", "knowledge_base_id", "harness_id", "harness_kind", "permission_mode", "model_profile_id", "model"):
            if event.get(key):
                attributes[key] = str(event[key])
        if event.get("question_id"):
            attributes["question_id"] = str(event["question_id"])
        # The per-run model-call authorization is part of the run record: the UI
        # needs the same budget after a reload (the SSE event alone is ephemeral).
        if event.get("model_authorization_id"):
            attributes["model_authorization_id"] = str(event["model_authorization_id"])
        if event.get("model_call_limit") is not None:
            attributes["model_call_limit"] = max(0, int(event["model_call_limit"]))
        if event.get("model_call_allowed_purposes") is not None:
            attributes["model_call_allowed_purposes"] = [
                str(item)[:40] for item in (event.get("model_call_allowed_purposes") or [])
                if isinstance(item, str)
            ]
        if event.get("model_call_allow_fallback") is not None:
            attributes["model_call_allow_fallback"] = bool(event["model_call_allow_fallback"])
    elif kind == "harness_started":
        event_type = "execution.harness.started"
        attributes.update({
            "harness_id": str(event.get("harness_id") or ""),
            "harness_kind": str(event.get("harness_kind") or ""),
            "protocol": str(event.get("protocol") or "")[:40],
        })
    elif kind == "message":
        event_type = "execution.message.created"
        attributes["chars"] = len(str(event.get("text") or ""))
        attributes["role"] = "assistant"
    elif kind == "tool_call_started":
        event_type = "execution.tool.started"
        attributes["step_id"] = str(event.get("step_id") or "")
        attributes["tool"] = str(event.get("tool") or "")
    elif kind == "tool_call.out_of_policy":
        # 外部 Harness 原生工具不经 Tool Gateway（G18）：平台只采事件，越界
        # 调用单独留痕，不能混进正常 tool 生命周期。
        event_type = "execution.tool.out_of_policy"
        attributes["step_id"] = str(event.get("step_id") or "")
        attributes["tool"] = str(event.get("tool") or "")
        attributes["reason"] = str(event.get("reason") or "bypasses_tool_gateway")[:80]
    elif kind == "acp_permission_request":
        # ACP 权限桥（G20）：请求被平台策略拒绝前先留痕，供审批面回看。
        event_type = "execution.approval.requested"
        attributes["tool_call_id"] = str(event.get("tool_call_id") or "")
        attributes["tool"] = str(event.get("tool") or "")
        attributes["outcome"] = "cancelled"
    elif kind == "tool_call_finished":
        raw = str(event.get("status") or "").strip().lower()
        status = "succeeded" if raw in {"completed", "succeeded", "success", "ok"} else "failed"
        event_type = f"execution.tool.{status}"
        attributes.update({
            "step_id": str(event.get("step_id") or ""),
            "tool": str(event.get("tool") or ""),
            "latency_ms": max(0, int(event.get("duration_ms") or 0)),
        })
        if event.get("error"):
            attributes["error"] = str(event["error"])[:1000]
    elif kind == "usage":
        event_type = "execution.usage.reported"
        attributes.update({
            "prompt_tokens": max(0, int(event.get("prompt_tokens") or 0)),
            "completion_tokens": max(0, int(event.get("completion_tokens") or 0)),
            "model": str(event.get("model") or "")[:160],
        })
    elif kind == "planner":
        # 规划来源是解释“为什么这轮是规则回退”的唯一持久记录；只存决策元数据。
        event_type = "execution.planner.selected"
        attributes.update({
            "mode": str(event.get("mode") or "rules")[:20],
            "reason": str(event.get("reason") or "")[:80],
            "model": str(event.get("model") or "")[:160],
            "error": str(event.get("error") or "")[:80],
            "fallback": bool(event.get("fallback")),
            "degraded": bool(event.get("degraded")),
            "candidates": [str(name)[:80] for name in (event.get("candidates") or [])][:20],
            "planned_steps": [str(name)[:80] for name in (event.get("planned_steps") or [])][:20],
        })
    elif kind in {"plan", "replan"}:
        event_type = "execution.plan.created"
        steps = event.get("steps") or []
        attributes["steps"] = [
            {
                "step_id": str(step.get("step_id") or ""),
                "tool": str(step.get("tool") or ""),
                **({"agent_name": str(step.get("agent_name"))[:160]} if step.get("agent_name") else {}),
                **({"description": str(step.get("description"))[:240]} if step.get("description") else {}),
            }
            for step in steps
            if isinstance(step, dict)
        ][:50]
        attributes["attributes"] = {
            "iteration": max(1, int(event.get("iteration") or 1)),
            "replan": kind == "replan",
            **({"decision": str(event.get("decision") or "")[:500]} if event.get("decision") else {}),
        }
        tool_search = event.get("tool_search")
        if isinstance(tool_search, dict) and tool_search:
            # 只留计数与工具名：目录正文和参数都不进事件表。
            attributes["tool_search"] = {
                "limit": max(0, int(tool_search.get("limit") or 0)),
                "deferred": max(0, int(tool_search.get("deferred") or 0)),
                "catalog": max(0, int(tool_search.get("catalog") or 0)),
                "omitted": max(0, int(tool_search.get("omitted") or 0)),
                "expanded": [str(name)[:80] for name in (tool_search.get("expanded") or [])][:10],
                **({"expansion": str(tool_search.get("expansion"))[:40]} if tool_search.get("expansion") else {}),
                **({"reason": str(tool_search.get("reason"))[:40]} if tool_search.get("reason") else {}),
            }
    elif kind == "step_started":
        event_type = "execution.step.started"
        attributes["step_id"] = str(event.get("step_id") or "")
        attributes["tool"] = str(event.get("tool") or "")
    elif kind == "step_finished":
        raw = str(event.get("status") or "")
        status = execution_status(raw)
        if status == "succeeded":
            event_type = "execution.step.succeeded"
        elif status == "failed":
            event_type = "execution.step.failed"
        elif status == "skipped":
            event_type = "execution.step.skipped"
        elif status == "waiting_approval":
            event_type = "execution.step.waiting_approval"
            index_status = "waiting_approval"
        elif status == "waiting_input":
            event_type = "execution.step.waiting_input"
            index_status = "waiting_input"
        elif status == "cancelled":
            event_type = "execution.step.cancelled"
        elif status == "uncertain":
            # 动作可能已生效但没有确认结果：既不进 succeeded 也不进 failed，
            # 否则界面会把它显示成「失败，可重试」。
            event_type = "execution.step.uncertain"
            index_status = "uncertain"
        else:
            event_type = "execution.step.started"
        attributes.update(
            {
                "step_id": str(event.get("step_id") or ""),
                "tool": str(event.get("tool") or ""),
                "latency_ms": max(0, int(event.get("duration_ms") or 0)),
                "attempts": max(0, int(event.get("attempts") or 0)),
            }
        )
        if event.get("error"):
            attributes["error"] = str(event["error"])[:2000]
        attributes["attributes"] = {
            "iteration": max(1, int(event.get("iteration") or 1)),
            **({"result_summary": str(event.get("result_summary"))[:500]} if event.get("result_summary") else {}),
        }
    elif kind == "question":
        event_type = "execution.question.asked"
        attributes.update({
            "question_id": str(event.get("question_id") or ""),
            "step_id": str(event.get("step_id") or ""),
            "question": str(event.get("question") or "")[:500],
        })
        raw_options = event.get("options")
        if isinstance(raw_options, list):
            attributes["options"] = [str(item)[:120] for item in raw_options][:4]
    elif kind == "question_answered":
        event_type = "execution.question.answered"
        attributes["question_id"] = str(event.get("question_id") or "")
        attributes["answer_chars"] = max(0, int(event.get("answer_chars") or 0))
    elif kind == "knowledge.error":
        event_type = "execution.knowledge.failed"
        attributes.update({
            "stage": str(event.get("stage") or "retrieval")[:40],
            "error": str(event.get("error") or "")[:80],
        })
    elif kind == "answer":
        event_type = "execution.answer.ready"
        attributes["answer_chars"] = len(str(event.get("answer") or ""))
        attributes["citation_count"] = len(event.get("citations") or [])
    elif kind == "done":
        status = execution_status(event.get("status"))
        index_status = status
        event_type = _done_type(status)
        if event.get("approval_id"):
            attributes["approval_id"] = str(event["approval_id"])
        if event.get("question_id"):
            attributes["question_id"] = str(event["question_id"])
        if event.get("summary"):
            attributes["summary"] = str(event["summary"])[:1000]
    elif kind == "error":
        status = "failed"
        index_status = "failed"
        event_type = "execution.run.failed"
        attributes["error"] = str(event.get("detail") or event.get("error") or "")[:2000]
    elif kind == "team_started":
        event_type = "execution.team.started"
        attributes["team_id"] = str(event.get("team_id") or "")
        attributes["task_count"] = max(0, int(event.get("task_count") or 0))
        attributes["max_parallel"] = max(0, int(event.get("max_parallel") or 0))
    elif kind == "team_task_started":
        event_type = "execution.team.task.started"
        attributes["task_key"] = str(event.get("task_key") or "")
        attributes["title"] = str(event.get("title") or "")[:200]
        attributes["agent_id"] = str(event.get("agent_id") or "")
        attributes["step_id"] = attributes["task_key"]
    elif kind == "team_task_finished":
        task_status = str(event.get("status") or "").strip().lower()
        status = "succeeded" if task_status in {"succeeded", "completed"} else "failed"
        event_type = (
            "execution.team.task.succeeded" if status == "succeeded"
            else "execution.team.task.failed"
        )
        attributes.update({
            "task_key": str(event.get("task_key") or ""),
            "title": str(event.get("title") or "")[:200],
            "child_run_id": str(event.get("child_run_id") or ""),
        })
        if event.get("error"):
            attributes["error"] = str(event["error"])[:1000]
    elif kind == "team_done":
        status = execution_status(event.get("status"))
        if status not in TERMINAL:
            status = "failed"
        index_status = status
        event_type = _team_done_type(status)
        attributes["failed"] = max(0, int(event.get("failed") or 0))
        if event.get("summary"):
            attributes["summary"] = str(event["summary"])[:1000]
    elif kind == "fix_loop_started":
        # BRT-13 回链：源 QA run 已终态，本事件只补充时间线，不改变索引状态。
        event_type = "execution.fix_loop.started"
        attributes["team_run_id"] = str(event.get("team_run_id") or "")
        attributes["team_id"] = str(event.get("team_id") or "")
        failed_checks = event.get("failed_checks")
        attributes["failed_checks"] = [
            str(value)[:64] for value in (failed_checks if isinstance(failed_checks, list) else [])
        ][:20]
    elif kind.startswith("guidance."):
        # Guidance events carry retrieval metadata only; the caller guarantees
        # no guide body is put on the event.
        event_type = kind
        for key, value in event.items():
            if key == "type" or value is None:
                continue
            if isinstance(value, (str, int, float, bool, list, dict)):
                attributes[key] = value
    elif kind == "context.bill":
        # 账单只保留数字与命中理由，不含来源正文：正文已经在提示词里，不需要
        # 再进事件表，也避免把规范/文档内容复制进日志。
        event_type = "execution.context.bill"
        attributes["tokens"] = max(0, int(event.get("tokens") or 0))
        attributes["budget_tokens"] = max(0, int(event.get("budget_tokens") or 0))
        attributes["truncated"] = bool(event.get("truncated"))
        attributes["model"] = str(event.get("model") or "")[:80]
        attributes["sections"] = [
            {
                "section": str(item.get("section") or "")[:40],
                "items": max(0, int(item.get("items") or 0)),
                "tokens": max(0, int(item.get("tokens") or 0)),
                "budget_tokens": max(0, int(item.get("budget_tokens") or 0)),
                "dropped": max(0, int(item.get("dropped") or 0)),
                "truncated": bool(item.get("truncated")),
                "reasons": [str(reason)[:120] for reason in (item.get("reasons") or [])][:6],
            }
            for item in (event.get("sections") or [])
            if isinstance(item, dict) and item.get("section")
        ][:9]
        # 统计范围决定这个账单能解释什么：旧事件没有该字段，前端按 legacy 处理。
        attributes["coverage"] = str(event.get("coverage") or "legacy")[:40]
        attributes["estimate_method"] = str(event.get("estimate_method") or "")[:40]
        # 用户附件只保留回执元信息与摘要，正文不进事件表。
        attributes["attachments"] = [
            {
                "id": str(item.get("id") or "")[:80],
                "kind": str(item.get("kind") or "")[:20],
                "label": str(item.get("label") or "")[:200],
                "status": str(item.get("status") or "included")[:20],
                "reason_code": str(item.get("reason_code") or "")[:40],
                "estimated_tokens": max(0, int(item.get("estimated_tokens") or 0)),
                "content_hash": str(item.get("content_hash") or "")[:100],
            }
            for item in (event.get("attachments") or [])
            if isinstance(item, dict) and item.get("id")
        ][:10]
    elif kind == "context.snapshot":
        # 调用级快照摘要：只留预算、计量与计数；逐项清单按需从快照接口读取。
        event_type = "execution.context.snapshot"
        attributes["snapshot_id"] = str(event.get("snapshot_id") or "")[:64]
        attributes["phase"] = str(event.get("phase") or "answer")[:24]
        attributes["attempt"] = max(1, int(event.get("attempt") or 1))
        attributes["coverage"] = str(event.get("coverage") or "model_request")[:24]
        attributes["estimate_method"] = str(event.get("estimate_method") or "")[:40]
        attributes["estimated_input_tokens"] = max(0, int(event.get("estimated_input_tokens") or 0))
        attributes["budget_tokens"] = max(0, int(event.get("budget_tokens") or 0))
        attributes["included_count"] = max(0, int(event.get("included_count") or 0))
        attributes["omitted_count"] = max(0, int(event.get("omitted_count") or 0))
        attributes["truncated"] = bool(event.get("truncated"))
        # 快照写入失败时保留异常类型，避免把「没有解释」当成「没有超限」。
        attributes["error"] = str(event.get("error") or "")[:80]
    elif kind == "route_hint":
        event_type = "execution.route.hinted"
        attributes["bias"] = str(event.get("bias") or "")[:40]
        attributes["keywords"] = [
            str(item)[:80] for item in (event.get("keywords") or []) if isinstance(item, (str, int))
        ][:8]
        attributes["prefilled_step"] = bool(event.get("prefilled_step"))
    elif kind == "verification_candidates":
        event_type = "execution.verification.candidates"
        attributes["candidates"] = [
            {
                "command": str(item.get("command") or "")[:300],
                "source": str(item.get("source") or "")[:120],
                "task": str(item.get("task") or "")[:40],
            }
            for item in (event.get("candidates") or [])
            if isinstance(item, dict) and item.get("command")
        ][:6]
    elif kind == "step_diff":
        event_type = "execution.step.diff"
        attributes["step_id"] = str(event.get("step_id") or "")
        attributes["path"] = str(event.get("path") or "")[:240]
        attributes["undo_basis"] = str(event.get("undo_basis") or "none")[:20]
        hunks = event.get("hunks")
        attributes["hunks"] = hunks[:20] if isinstance(hunks, list) else []
    elif kind == "step_verification":
        event_type = "execution.step.verification"
        attributes["step_id"] = str(event.get("step_id") or "")
        attributes["command"] = str(event.get("command") or "")[:500]
        attributes["verification_status"] = str(event.get("status") or "not_run")[:20]
        attributes["output_tail"] = str(event.get("output_tail") or "")[-4000:]
    elif kind == "step_recovery":
        # 恢复动作只记录决策元数据：重试还是先观察、第几次、等多久。
        # 不写凭证、不写完整工具参数，detail 是给人看的短句。
        event_type = "execution.step.recovery"
        attributes["step_id"] = str(event.get("step_id") or "")
        attributes["tool"] = str(event.get("tool") or "")
        attributes["reason"] = str(event.get("reason") or "")[:40]
        attributes["attempt"] = max(0, int(event.get("attempt") or 0))
        attributes["max_attempts"] = max(0, int(event.get("max_attempts") or 0))
        attributes["delay_ms"] = max(0, int(event.get("delay_ms") or 0))
        attributes["requires_observation"] = bool(event.get("requires_observation"))
        # null 表示"停止自动重试、先重新观察"，与字段缺失不是一回事，必须显式写出。
        next_attempt = event.get("next_attempt")
        attributes["next_attempt"] = None if next_attempt is None else max(0, int(next_attempt))
        if event.get("detail"):
            attributes["detail"] = str(event["detail"])[:500]
    else:
        return None

    payload = {
        "run_id": run_id,
        "run_kind": run_kind,
        "status": status,
        "sequence": sequence,
        **attributes,
    }
    return event_type, status, index_status, payload


#: Point events: no start/end lifecycle, so each projects to one finished span.
_POINT_SPAN_TYPE = {
    "execution.harness.started": "run",
    "execution.plan.created": "agent",
    "execution.planner.selected": "agent",
    "execution.usage.reported": "model",
    "execution.message.created": "message",
    "execution.answer.ready": "message",
    "execution.approval.requested": "approval",
    "execution.approval.resolved": "approval",
    "execution.tool.out_of_policy": "tool",
    "execution.question.asked": "question",
    "execution.question.answered": "question",
    "execution.artifact.created": "artifact",
}

#: Lifecycle events: ``start`` creates a running span, ``mark`` updates it
#: in-place, ``end`` closes it. key_kind picks the deterministic span id so the
#: start and end events target the *same* span (flame-graph friendly).
_SPAN_LIFECYCLE = {
    "execution.run.queued": ("run", "run", "start"),
    "execution.run.started": ("run", "run", "start"),
    "execution.run.waiting_approval": ("run", "run", "mark"),
    "execution.run.succeeded": ("run", "run", "end"),
    "execution.run.failed": ("run", "run", "end"),
    "execution.run.cancelled": ("run", "run", "end"),
    "execution.step.started": ("agent", "step", "start"),
    "execution.step.waiting_approval": ("agent", "step", "mark"),
    "execution.step.succeeded": ("agent", "step", "end"),
    "execution.step.failed": ("agent", "step", "end"),
    "execution.step.skipped": ("agent", "step", "end"),
    "execution.step.cancelled": ("agent", "step", "end"),
    "execution.tool.started": ("tool", "tool", "start"),
    "execution.tool.succeeded": ("tool", "tool", "end"),
    "execution.tool.failed": ("tool", "tool", "end"),
    "execution.team.started": ("run", "run", "start"),
    "execution.team.succeeded": ("run", "run", "end"),
    "execution.team.failed": ("run", "run", "end"),
    "execution.team.cancelled": ("run", "run", "end"),
    "execution.team.task.started": ("agent", "task", "start"),
    "execution.team.task.succeeded": ("agent", "task", "end"),
    "execution.team.task.failed": ("agent", "task", "end"),
}


def _stable_span_id(*parts: str) -> str:
    """A deterministic span id so start and end events target the same span."""
    return hashlib.sha256("|".join(parts).encode("utf-8")).hexdigest()[:16]


def _span_status(event_type: str) -> str:
    if event_type.endswith((".succeeded", ".resolved", ".ready")):
        return "succeeded"
    if event_type.endswith(".cancelled"):
        return "cancelled"
    if event_type.endswith(".failed"):
        return "failed"
    return "running"


def _span_name(event_type: str, payload: dict) -> str:
    tool = str(payload.get("tool") or "").strip()
    if tool:
        return tool
    title = str(payload.get("title") or "").strip()
    if title:
        return title
    step = str(payload.get("step_id") or "").strip()
    if step:
        return step
    task_key = str(payload.get("task_key") or "").strip()
    if task_key:
        return task_key
    return event_type


def _project_trace_span(db, tenant_id: str, run_id: str, event_type: str, payload: dict) -> tuple[str, str]:
    """Keep the ``traces``/``spans`` projection in sync with ``run_events``.

    Lifecycle events (run/step/tool started + finished) collapse onto one span
    via a deterministic ``span_id``; point events stay one-shot. The trace is
    created lazily from ``execution_runs.trace_id``. Best-effort by contract: a
    projection failure must never lose the event or fail the run.

    The projection runs inside a savepoint: a rejected span type would otherwise
    abort the surrounding transaction and take the ``run_events`` insert with it.
    """
    try:
        db.execute("SAVEPOINT span_projection")
    except Exception:  # a driver without savepoint support keeps the old behaviour
        pass
    trace_id = ""
    try:
        row = db.execute(
            "SELECT trace_id FROM execution_runs WHERE tenant_id=? AND id=?", (tenant_id, run_id)
        ).fetchone()
        trace_id = (row["trace_id"] if row else "") or ""
        if not trace_id:
            trace_id = secrets.token_hex(16)
            db.execute(
                "UPDATE execution_runs SET trace_id=? WHERE tenant_id=? AND id=?",
                (trace_id, tenant_id, run_id),
            )
        exists = db.execute(
            "SELECT 1 FROM traces WHERE tenant_id=? AND trace_id=?", (tenant_id, trace_id)
        ).fetchone()
        if not exists:
            db.execute(
                "INSERT INTO traces(id,tenant_id,execution_id,trace_id,status,started_at) "
                "VALUES(?,?,?,?,'running',now())",
                (str(uuid.uuid4()), tenant_id, run_id, trace_id),
            )
    except Exception as error:  # trace projection is best effort
        logger.warning("could not project trace run_id=%s: %s", run_id, error)
        try:
            db.execute("ROLLBACK TO SAVEPOINT span_projection")
            db.execute("RELEASE SAVEPOINT span_projection")
        except Exception:
            pass
        return trace_id or secrets.token_hex(16), ""

    run_span_id = _stable_span_id("run", run_id)
    lifecycle = _SPAN_LIFECYCLE.get(event_type)
    try:
        if lifecycle:
            span_type, key_kind, phase = lifecycle
            if key_kind == "run":
                span_id = run_span_id
                parent_span_id = ""
            elif key_kind == "task":
                span_id = _stable_span_id("task", run_id, str(payload.get("task_key") or ""))
                parent_span_id = run_span_id
            else:
                step_id = str(payload.get("step_id") or "")
                if key_kind == "tool":
                    span_id = _stable_span_id("tool", run_id, step_id, str(payload.get("tool") or ""))
                else:
                    span_id = _stable_span_id(key_kind, run_id, step_id)
                parent_span_id = run_span_id
            status = _span_status(event_type)
            name = _span_name(event_type, payload)
            if phase == "end":
                db.execute(
                    "INSERT INTO spans"
                    "(id,tenant_id,trace_id,span_id,parent_span_id,run_id,span_type,name,status,attributes,started_at,ended_at) "
                    "VALUES(?,?,?,?,?,?,?,?,?,?,now(),now()) "
                    "ON CONFLICT(tenant_id,span_id) DO UPDATE SET "
                    "status=EXCLUDED.status, span_type=EXCLUDED.span_type, name=EXCLUDED.name, "
                    "ended_at=now(), attributes=EXCLUDED.attributes",
                    (
                        str(uuid.uuid4()), tenant_id, trace_id, span_id, parent_span_id, run_id,
                        span_type, name, status, payload,
                    ),
                )
            else:
                db.execute(
                    "INSERT INTO spans"
                    "(id,tenant_id,trace_id,span_id,parent_span_id,run_id,span_type,name,status,attributes,started_at,ended_at) "
                    "VALUES(?,?,?,?,?,?,?,?,?,?,now(),NULL) "
                    "ON CONFLICT(tenant_id,span_id) DO UPDATE SET "
                    "status=EXCLUDED.status, span_type=EXCLUDED.span_type, name=EXCLUDED.name, "
                    "attributes=EXCLUDED.attributes",
                    (
                        str(uuid.uuid4()), tenant_id, trace_id, span_id, parent_span_id, run_id,
                        span_type, name, status, payload,
                    ),
                )
        else:
            span_id = secrets.token_hex(8)
            db.execute(
                "INSERT INTO spans"
                "(id,tenant_id,trace_id,span_id,parent_span_id,run_id,span_type,name,status,attributes,started_at,ended_at) "
                "VALUES(?,?,?,?,?,?,?,?,?,?,now(),now())",
                (
                    str(uuid.uuid4()), tenant_id, trace_id, span_id, run_span_id, run_id,
                    _POINT_SPAN_TYPE.get(event_type, "span"), event_type, _span_status(event_type), payload,
                ),
            )
    except Exception as error:  # span projection is best effort
        logger.warning("could not project span run_id=%s: %s", run_id, error)
        try:
            db.execute("ROLLBACK TO SAVEPOINT span_projection")
        except Exception:
            pass
    try:
        db.execute("RELEASE SAVEPOINT span_projection")
    except Exception:
        pass
    return trace_id, span_id


def append_run_event(
    tenant_id: str,
    run_id: str,
    event: dict[str, Any],
    *,
    kind: str = RUN_KIND,
    created_by: str | None = None,
    permission_mode: str = "default",
) -> int | None:
    """Persist one event; returns its sequence, or ``None`` when skipped.

    A failure is logged and swallowed: execution must not fail because the
    observability write failed. The SSE reader will simply not see this event.
    """
    if not tenant_id or not run_id:
        return None
    if str(event.get("type") or "") not in PERSISTED:
        return None

    db = None
    try:
        db = connect(tenant_id)
        row = db.execute(
            "UPDATE execution_runs SET next_sequence=next_sequence+1 "
            "WHERE tenant_id=? AND id=? RETURNING next_sequence",
            (tenant_id, run_id),
        ).fetchone()
        if not row:
            # Legacy/resumed run created before execution_runs existed.
            db.execute(
                "INSERT INTO execution_runs"
                "(id,tenant_id,kind,status,subject_id,created_by,permission_mode) "
                "VALUES(?,?,?,?,?,?,?) ON CONFLICT(id) DO NOTHING",
                (run_id, tenant_id, kind, "running", run_id, created_by, permission_mode),
            )
            row = db.execute(
                "UPDATE execution_runs SET next_sequence=next_sequence+1 "
                "WHERE tenant_id=? AND id=? RETURNING next_sequence",
                (tenant_id, run_id),
            ).fetchone()
        if not row:
            db.rollback()
            return None
        sequence = int(row["next_sequence"])
        mapped = map_event(event, run_id, sequence, kind)
        if mapped is None:
            db.rollback()
            return None
        event_type, status, index_status, payload = mapped
        trace_id, span_id = _project_trace_span(db, tenant_id, run_id, event_type, payload)
        db.execute(
            "INSERT INTO run_events(id,tenant_id,run_id,sequence,event_type,payload,trace_id,span_id) "
            "VALUES(?,?,?,?,?,?,?,?) ON CONFLICT(tenant_id,run_id,sequence) DO NOTHING",
            (str(uuid.uuid4()), tenant_id, run_id, sequence, event_type, payload, trace_id, span_id),
        )
        db.execute(
            # Terminal runs are final: a late/duplicated event must not drag a
            # succeeded/failed/cancelled run back into a non-terminal state.
            "UPDATE execution_runs SET "
            "status=CASE WHEN status IN ('succeeded','failed','cancelled') "
            "THEN status ELSE COALESCE(?,status) END, "
            "started_at=CASE WHEN started_at IS NULL AND ? IN ('running','waiting_approval','waiting_input') "
            "THEN now() ELSE started_at END, "
            "completed_at=CASE WHEN ? IN ('succeeded','failed','cancelled') "
            "THEN COALESCE(completed_at, now()) ELSE completed_at END "
            "WHERE tenant_id=? AND id=?",
            (index_status, index_status, index_status, tenant_id, run_id),
        )
        db.commit()
        if index_status == "failed" and created_by:
            try:
                from services.api.push import notify_run_failed

                notify_run_failed(
                    db,
                    tenant_id=str(tenant_id),
                    user_id=str(created_by),
                    run_id=str(run_id),
                    error=str(event.get("error") or "") or None,
                )
            except Exception:
                pass
        return sequence
    except Exception as error:  # observability must not break the run
        logger.warning("could not persist run event type=%s run_id=%s: %s", event.get("type"), run_id, error)
        if db is not None:
            try:
                db.rollback()
            except Exception:
                pass
        return None
    finally:
        if db is not None:
            db.close()


def ensure_execution_run(
    db,
    tenant_id: str,
    run_id: str,
    *,
    status: str = "running",
    created_by: str | None = None,
    project_id: str | None = None,
    task_id: str | None = None,
    schedule_id: str | None = None,
    kind: str = RUN_KIND,
    permission_mode: str = "default",
    repository_id: str | None = None,
    workspace_id: str | None = None,
    worktree_id: str | None = None,
) -> None:
    """Create the unified index row inside the caller's transaction."""
    db.execute(
        "INSERT INTO execution_runs"
        "(id,tenant_id,project_id,task_id,schedule_id,kind,status,subject_id,created_by,"
        "permission_mode,repository_id,workspace_id,worktree_id) "
        "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?) ON CONFLICT(id) DO UPDATE SET "
        "project_id=COALESCE(execution_runs.project_id, EXCLUDED.project_id), "
        "task_id=COALESCE(execution_runs.task_id, EXCLUDED.task_id), "
        "schedule_id=COALESCE(execution_runs.schedule_id, EXCLUDED.schedule_id), "
        "repository_id=COALESCE(execution_runs.repository_id, EXCLUDED.repository_id), "
        "workspace_id=COALESCE(execution_runs.workspace_id, EXCLUDED.workspace_id), "
        "worktree_id=COALESCE(execution_runs.worktree_id, EXCLUDED.worktree_id), "
        "status=CASE WHEN execution_runs.status IN ('succeeded','failed','cancelled') "
        "THEN execution_runs.status ELSE EXCLUDED.status END, "
        "permission_mode=EXCLUDED.permission_mode",
        (
            run_id, tenant_id, project_id, task_id, schedule_id, kind, status,
            run_id, created_by, permission_mode, repository_id, workspace_id, worktree_id,
        ),
    )


def mark_execution_status(tenant_id: str, run_id: str, status: str) -> None:
    """Update the index when a run fails without emitting a final event."""
    if not tenant_id or not run_id:
        return
    db = None
    try:
        db = connect(tenant_id)
        db.execute(
            "UPDATE execution_runs SET "
            "status=CASE WHEN status IN ('succeeded','failed','cancelled') THEN status ELSE ? END, "
            "started_at=COALESCE(started_at, now()), "
            "completed_at=CASE WHEN ? IN ('succeeded','failed','cancelled') "
            "THEN COALESCE(completed_at, now()) ELSE completed_at END "
            "WHERE tenant_id=? AND id=?",
            (execution_status(status), execution_status(status), tenant_id, run_id),
        )
        db.commit()
    except Exception as error:
        logger.warning("could not update execution status run_id=%s: %s", run_id, error)
    finally:
        if db is not None:
            db.close()
