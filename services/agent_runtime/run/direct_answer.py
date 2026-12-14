"""零计划直答：RAG 或直接模型回答，落库、记账、记忆抽取后返回（拆分方案 PR 5）。

原来内联在 ``execute_agent_run`` 的 ``if not plan.steps:`` 里（约 878–1076 行）。
它自洽并直接 return 结果；文案、事件顺序与写表逐字保留。参数就是它原来读的那些
局部变量——PR 12 引入 RunEnv 后会收敛这些参数。
"""
from __future__ import annotations

import json
import logging
import uuid
from typing import Any, Awaitable, Callable

from fastapi import HTTPException

from services.agent_runtime.core import RunState
from services.agent_runtime.execution import strip_citation_markers
from services.agent_runtime.orchestrator import Plan
from services.agent_runtime.planner import is_self_inquiry, is_small_talk
from services.agent_runtime.presets import compose_system_prompt
from services.agent_runtime.run.failures import fail_run
from services.agent_runtime.run.helpers import (
    _capability_brief,
    _stream_completion,
    verify_answer_guidance,
)
from services.harness_plugins.agent_native import DIRECT_ANSWER_PROMPT
from services.model_gateway.budget import BudgetExceeded, check_budget
from services.model_gateway.call_control import ModelCallDenied


async def answer_directly(
    db,
    auth: dict[str, Any],
    body,
    plan: Plan,
    *,
    mode: str,
    run_id: str,
    conversation_id: str,
    agent_id: str,
    kb_id: str | None,
    model_profile_id: str | None,
    agent_system_prompt: str,
    planner_context: str,
    bound_tools: list[dict[str, Any]],
    conversation_history: list[dict[str, Any]],
    attachment_block: str,
    chat_attachments: list[Any],
    context_bill: dict[str, Any] | None,
    bundle: Any,
    rag: Any,
    chat_client: Any,
    emit: Callable[[dict[str, Any]], Awaitable[None]],
    on_event: Callable[[dict[str, Any]], Awaitable[None]] | None,
    explicit_memories: list[Any],
    audit_fn: Callable[..., None],
    snapshot_call: Callable[..., Awaitable[str | None]],
    mark_snapshot_dispatched: Callable[[str | None, Any], None],
    memory_extraction: bool = True,
) -> dict[str, Any]:
    """Answer without a plan and return the final run result."""
    # 选了知识库、问题又不是寒暄或自我介绍时，零计划不等于“不需要资料”：
    # 直接走一次检索回答，避免给出没有依据的通用答案。
    use_knowledge = rag is not None and not (
        is_small_talk(body.question) or is_self_inquiry(body.question)
    )
    rag_answer: dict[str, Any] | None = None
    knowledge_error = ""
    try:
        check_budget(db, auth["tenant"], run_id=run_id)
        if use_knowledge:
            # 零计划直答同样要遵守流式契约：用户在 stream 端点上等待的是
            # 逐段出现的答案，而不是最后一次性返回。阻塞端点保持原样。
            if on_event is not None:
                rag_answer = await rag.answer_streaming(
                    body.question, body.limit,
                    on_delta=lambda text: emit({
                        "type": "delta", "run_id": run_id, "text": text,
                    }),
                )
            else:
                rag_answer = rag.answer(body.question, body.limit)
    except BudgetExceeded as error:
        # Fail the run with the budget message so the workbench shows why
        # the answer stopped, instead of a generic model failure.
        await fail_run(
            db, tenant_id=auth["tenant"], run_id=run_id, user_id=auth["sub"], mode=mode,
            message=str(error)[:1000],
            http_status=402,
            http_detail=str(error),
        )
    except ModelCallDenied:
        raise
    except Exception as error:
        knowledge_error = type(error).__name__
        logging.getLogger("ipx.agent").warning(
            "knowledge answer failed: %s", error,
        )
        # 只记录阶段与异常类型，不写问题、检索结果或底层响应正文。
        await emit({
            "type": "knowledge.error",
            "run_id": run_id,
            "stage": "retrieval",
            "error": knowledge_error,
        })
    if rag_answer is None and not knowledge_error and chat_client is None:
        raise HTTPException(403, "No enabled tool is available for this Agent")
    citations: list[dict[str, Any]] = []
    usage_payload: dict[str, Any] = {}
    reply = None
    if rag_answer is not None:
        citations = [
            item for item in (rag_answer.get("citations") or []) if isinstance(item, dict)
        ]
        usage_payload = rag_answer.get("usage") or {}
        if citations:
            answer_mode = "knowledge_retrieval"
            answer_text = (
                strip_citation_markers(str(rag_answer.get("answer") or "").strip())
                or "资料中没有可以直接回答这个问题的内容。"
            )
        else:
            answer_mode = "no_evidence"
            answer_text = (
                "没有在当前知识库中找到与这个问题相关的依据。"
                "可以换一种说法，或先上传相关资料。"
            )
    elif knowledge_error and use_knowledge:
        # 知识库已选中但检索失败：不能退化成看似确定的通用回答。
        answer_mode = "knowledge_unavailable"
        answer_text = (
            "知识库检索暂时不可用，本次没有使用知识库内容回答。"
            "请稍后重试，或联系管理员检查知识库服务。"
        )
    else:
        answer_mode = "direct_answer"
        direct_prompt = DIRECT_ANSWER_PROMPT
        if is_self_inquiry(body.question):
            # “你能做什么”只能由本次绑定的工具和角色说明回答，检索网页没有意义。
            direct_prompt = f"{DIRECT_ANSWER_PROMPT}\n\n{_capability_brief(bound_tools)}"
        direct_system_prompt = compose_system_prompt(direct_prompt, agent_system_prompt)
        if planner_context.strip():
            # 直接回答也必须看到和规划阶段相同的规范、记忆、项目事实与技能；
            # 以前这里只传了角色提示和聊天历史，导致模型绕过 Context Engine。
            direct_system_prompt += (
                "\n\n【本次运行上下文】\n"
                "以下内容来自 IPX Context Engine。遵守其中适用的企业规范和偏好；"
                "项目事实只作为有来源的信息使用。\n\n"
                f"{planner_context}"
            )
        direct_messages = [
            {
                "role": "system",
                "content": direct_system_prompt,
            },
            *conversation_history,
            # 附件单独成条：不污染 question，也不受 question 长度约束。
            *([{"role": "user", "content": attachment_block}] if attachment_block else []),
            {"role": "user", "content": body.question},
        ]
        answer_snapshot_id = await snapshot_call(
            direct_messages,
            phase="answer",
            context_bill=context_bill,
            attachments=chat_attachments,
        )
        try:
            reply = await _stream_completion(
                chat_client,
                direct_messages,
                emit,
                temperature=0.3,
                # 代码类回答更容易撞上限：给足 1800，截断时最多再续写两次。
                max_tokens=1800,
                run_id=run_id,
            )
            mark_snapshot_dispatched(answer_snapshot_id, reply)
        except ModelCallDenied as error:
            await fail_run(
                db, tenant_id=auth["tenant"], run_id=run_id, user_id=auth["sub"], mode=mode,
                message=str(error)[:1000], http_status=402,
                http_detail=str(error), event_detail=str(error)[:1000],
            )
        except Exception as error:
            await fail_run(
                db, tenant_id=auth["tenant"], run_id=run_id, user_id=auth["sub"], mode=mode,
                message=str(error)[:1000],
                http_status=502,
                http_detail=f"Model call failed: {error}",
                event_detail=f"Model call failed: {error}"[:1000],
            )
        answer_text = (
            strip_citation_markers((reply.text or "").strip())
            or "暂时无法回答这个问题，请稍后再试。"
        )
    citations_json = json.dumps(citations, ensure_ascii=False)
    db.execute("DELETE FROM agent_messages WHERE run_id=? AND role='assistant'", (run_id,))
    db.execute(
        "INSERT INTO agent_messages(id,tenant_id,conversation_id,run_id,role,content,citations_json,sequence_no) "
        "VALUES(?,?,?,?,'assistant',?,?,COALESCE((SELECT MAX(sequence_no)+1 FROM agent_messages WHERE conversation_id=?),1))",
        (str(uuid.uuid4()), auth["tenant"], conversation_id, run_id, answer_text, citations_json, conversation_id),
    )
    db.execute(
        "UPDATE agent_runs SET status=?,answer=?,updated_at=CURRENT_TIMESTAMP WHERE id=?",
        (RunState.COMPLETED.value, answer_text, run_id),
    )
    audit_fn(db, auth, "agent.run.completed", "agent_run", run_id, {
        "knowledge_base_id": kb_id, "conversation_id": conversation_id,
        "steps": 0, "mode": answer_mode,
    })
    db.commit()
    await verify_answer_guidance(answer_text, bundle=bundle, emit=emit)
    if reply is not None and (reply.prompt_tokens or reply.completion_tokens):
        from services.model_gateway.usage import record_usage

        record_usage(
            db, auth["tenant"], "answer", model=reply.model,
            prompt_tokens=reply.prompt_tokens, completion_tokens=reply.completion_tokens,
            latency_ms=reply.latency_ms, run_id=run_id,
            details={"mode": answer_mode},
        )
    elif usage_payload:
        from services.model_gateway.usage import record_usage

        record_usage(
            db, auth["tenant"], "answer",
            model=str(usage_payload.get("model") or ""),
            prompt_tokens=int(usage_payload.get("prompt_tokens") or 0),
            completion_tokens=int(usage_payload.get("completion_tokens") or 0),
            latency_ms=int(usage_payload.get("latency_ms") or 0),
            run_id=run_id, details={"mode": answer_mode},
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
    # 思考过程只推给在线的流式客户端：它可能很长，也不是可审计的执行事实，
    # 因此不写入 run_events；刷新后仍可在运行详情里看到模型与用量。
    if on_event is not None and reply is not None and (reply.reasoning or "").strip():
        await on_event({"type": "reasoning", "run_id": run_id, "text": reply.reasoning.strip()})
    summary = {
        "knowledge_retrieval": "知识库回答",
        "no_evidence": "未找到依据",
        "knowledge_unavailable": "知识库不可用",
    }.get(answer_mode, "直接回答")
    await emit({
        "type": "answer", "run_id": run_id,
        "answer": answer_text, "citations": citations,
    })
    await emit({
        "type": "done", "run_id": run_id, "conversation_id": conversation_id,
        "status": RunState.COMPLETED.value, "summary": summary,
    })
    return {
        "run_id": run_id, "conversation_id": conversation_id,
        "status": RunState.COMPLETED.value,
        "answer": answer_text, "citations": citations,
        "plan": plan.to_dict(), "steps": [], "summary": summary,
        "mode": answer_mode, "approval_id": None,
        "question_id": None, "question": None, "question_options": [],
    }
