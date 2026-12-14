"""运行收尾（拆分方案 PR 12）。

取消/验证声明/回答清洗、失败与暂停判定、助手消息与 run 终态落库、审计、
记忆与学习沉淀、审批派发、answer/done 事件以及最终结果字典，与搬迁前行为一致。
"""
from __future__ import annotations

import json
import logging
import uuid
from typing import Any

from services.agent_runtime.core import RunState
from services.agent_runtime.execution import (
    strip_citation_markers,
    strip_successful_tool_denials,
)
from services.agent_runtime.orchestrator import STATUS_WAITING_INPUT, summarize
from services.agent_runtime.run.failures import fail_run
from services.agent_runtime.run.helpers import (
    WEB_TOOL_NAMES,
    _is_code_change_request,
    dispatch_approval,
    verify_answer_guidance,
)
from services.api.routers.common import audit


async def finalize_run(
    *,
    db,
    auth,
    run_id: str,
    mode: str,
    question: str,
    conversation_id: str,
    kb_id,
    agent_id: str,
    model_profile_id,
    plan,
    outcomes,
    completed,
    failed,
    waiting,
    waiting_input,
    verification_summary: str,
    had_edits: bool,
    answer_text: str,
    citations: list,
    answer_from_rag: bool,
    executed_tools,
    bundle,
    explicit_memories,
    lease,
    resume_owner,
    emit,
    run_is_cancelled,
    memory_extraction: bool = True,
):
            cancelled = run_is_cancelled()
            if cancelled:
                # A cancel from the API wins even if the last step happened to finish
                # at the same moment. The run must not flip back to completed.
                answer_text = ""
                citations = []
            elif had_edits and verification_summary == "not_run":
                # 由代码追加，不依赖模型自觉：本轮改过文件却没有跑验证，必须显式声明。
                answer_text = (answer_text + "\n\n未执行验证。").strip()
            elif verification_summary in {"failed", "mixed"}:
                answer_text = (answer_text + "\n\n验证未通过，结果见执行记录。").strip()

            if not answer_from_rag:
                answer_text = strip_successful_tool_denials(answer_text, executed_tools)
            if completed and not answer_text:
                answer_text = "工具已成功执行，但没有返回可整理成回答的文本；请查看下方执行结果和来源。"
            answer_text = strip_citation_markers(answer_text)

            if failed and not completed and not cancelled:
                web_failures = [outcome for outcome in failed if outcome.tool in WEB_TOOL_NAMES]
                if web_failures:
                    # 联网读取是尽力而为：单页 404、链接不可达或内容类型不支持时，
                    # 应告诉用户失败原因，而不是把整个对话变成 502。
                    failure = web_failures[0]
                    detail = (failure.error or "未知错误").strip()
                    answer_text = (
                        f"无法读取该页面：{detail}。请确认链接可访问后重试，或换一个信息来源。"
                        if failure.tool == "web_fetch"
                        else f"联网工具执行失败：{detail}。请稍后重试或换一个信息来源。"
                    )
                else:
                    await fail_run(
                        db, tenant_id=auth["tenant"], run_id=run_id, user_id=auth["sub"], mode=mode,
                        message=failed[0].error,
                        http_status=502,
                        http_detail=f"Tool execution failed: {failed[0].error}",
                        event_detail=f"Tool execution failed: {failed[0].error}",
                        via_emit=True,
                        emit=emit,
                        event_run_id=True,
                    )

            approval_id = next((outcome.approval_id for outcome in outcomes if outcome.approval_id), None)
            question_id = next((outcome.question_id for outcome in outcomes if outcome.question_id), None)

            if waiting and not approval_id and not cancelled:
                # The approval gate refuses to let a run approve itself, and a tenant
                # with a single administrator has no peer. Fail loudly instead of
                # leaving the run parked in waiting_approval with nothing to decide.
                reason = (
                    "This tool needs approval from a second administrator; a run cannot approve its own "
                    "high-risk action. Add another admin to this tenant and retry."
                )
                await fail_run(
                    db, tenant_id=auth["tenant"], run_id=run_id, user_id=auth["sub"], mode=mode,
                    message=reason,
                    http_status=409,
                )

            # A code-change request is not complete merely because the model wrote a
            # code block. If it neither wrote a file nor paused for approval/input,
            # fail the run so the UI cannot present an unpersisted draft as success.
            if (
                _is_code_change_request(question)
                and not cancelled
                and not waiting
                and not waiting_input
                and not any(
                    outcome.status == "completed"
                    and outcome.tool in {"local_write_file", "local_apply_patch"}
                    for outcome in outcomes
                )
            ):
                reason = "编码任务没有成功写入本机工作区文件；本轮只生成了文本，不能标记为已完成。请重试或检查工具执行记录。"
                await fail_run(
                    db, tenant_id=auth["tenant"], run_id=run_id, user_id=auth["sub"], mode=mode,
                    message=reason,
                    http_status=409,
                )

            status = RunState.COMPLETED.value
            if cancelled:
                status = "cancelled"
            else:
                if waiting_input:
                    # The run pauses until the user answers the Agent's question.
                    status = STATUS_WAITING_INPUT
                if waiting:
                    # An approval pause is the stronger state: it needs an administrator.
                    status = "waiting_approval"
            if resume_owner and not lease.holds(db):
                # 收尾前再次确认租约：被接管后旧执行者不能写答案或终态。
                logging.getLogger("ipx.agent").warning(
                    "run %s stopped before finalising after losing the resume lease", run_id,
                )
                db.rollback()
                return {"run_id": run_id, "status": "running", "abandoned": True}
            paused_question = waiting_input[0].error if waiting_input else ""
            # 把暂停等待用户回答的问题文本与选项一起返回，桌面端据此就地渲染追问，
            # 而不是让用户看到一句空荡荡的「没有返回答案」。
            question_options: list[str] = []
            if question_id:
                qrow = db.execute(
                    "SELECT options_json FROM agent_run_questions WHERE id=? AND tenant_id=?",
                    (question_id, auth["tenant"]),
                ).fetchone()
                if qrow:
                    raw = qrow["options_json"]
                    question_options = raw if isinstance(raw, list) else json.loads(raw or "[]")
            db.execute("DELETE FROM agent_messages WHERE run_id=? AND role='assistant'", (run_id,))
            db.execute(
                "INSERT INTO agent_messages(id,tenant_id,conversation_id,run_id,role,content,citations_json,sequence_no) "
                "VALUES(?,?,?,?,'assistant',?,?,COALESCE((SELECT MAX(sequence_no)+1 FROM agent_messages WHERE conversation_id=?),1))",
                (str(uuid.uuid4()), auth["tenant"], conversation_id, run_id,
                 "运行已取消" if cancelled else (answer_text or paused_question or summarize(outcomes)),
                 json.dumps(citations, ensure_ascii=False, default=str), conversation_id),
            )
            db.execute(
                "UPDATE agent_runs SET status=?,answer=?,verification_summary=?,resume_owner=NULL,resume_lease_expires_at=NULL,"
                "updated_at=CURRENT_TIMESTAMP WHERE id=?",
                (status, answer_text, verification_summary, run_id),
            )
            if status in {RunState.COMPLETED.value, "cancelled"}:
                db.execute(
                    "UPDATE agent_run_questions SET status='cancelled',updated_at=CURRENT_TIMESTAMP "
                    "WHERE tenant_id=? AND run_id=? AND status='pending'",
                    (auth["tenant"], run_id),
                )
            audit(db, auth, "agent.run.cancelled" if cancelled else "agent.run.completed", "agent_run", run_id,
                  {"knowledge_base_id": kb_id, "conversation_id": conversation_id, "steps": len(plan.steps)})
            db.commit()
            if status == RunState.COMPLETED.value:
                await verify_answer_guidance(
                    answer_text or summarize(outcomes), bundle=bundle, emit=emit
                )
                if memory_extraction and not explicit_memories:
                    try:
                        from services.agent_runtime.memory import schedule_run_extraction

                        schedule_run_extraction(
                            auth["tenant"], auth["sub"], agent_id, conversation_id, run_id,
                            model_profile_id=model_profile_id,
                        )
                    except Exception:
                        logging.getLogger("ipx.agent").warning("could not schedule memory extraction", exc_info=True)
            if status not in {STATUS_WAITING_INPUT, "cancelled"}:
                await emit({
                    "type": "answer",
                    "run_id": run_id,
                    "answer": answer_text or summarize(outcomes),
                    "citations": citations,
                })
            if status == RunState.COMPLETED.value:
                try:
                    from services.agent_runtime import learning

                    if learning.enabled():
                        learning.create_candidate_from_run(db, auth["tenant"], run_id, auth["sub"])
                except Exception:  # learning must never fail a completed run
                    logging.getLogger("ipx.agent").warning("learning candidate creation failed", exc_info=True)
            if approval_id and not cancelled:
                await dispatch_approval(db, auth["tenant"], approval_id, run_id)

            await emit({
                "type": "done",
                "run_id": run_id,
                "conversation_id": conversation_id,
                "status": status,
                "approval_id": approval_id,
                "question_id": question_id,
                "summary": summarize(outcomes),
            })

            return {
                "run_id": run_id, "conversation_id": conversation_id, "status": status,
                "answer": answer_text, "citations": citations,
                "plan": plan.to_dict(),
                "steps": [outcome.to_dict() for outcome in outcomes],
                "summary": summarize(outcomes),
                "mode": "orchestrated",
                # Non-null only while the run is paused on the approval gate; callers
                # (Feishu worker, UI) use it to route the decision and to reply later.
                "approval_id": approval_id,
                # Non-null only while the run is paused waiting for the user's answer.
                "question_id": question_id,
                # 暂停追问的正文与选项；仅在 waiting_input 状态下非空。
                "question": paused_question or None,
                "question_options": question_options,
            }
