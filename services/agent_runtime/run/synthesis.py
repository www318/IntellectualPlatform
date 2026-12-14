"""答案合成（拆分方案 PR 11）。

纯知识检索的 RAG 兜底与多工具结果的模型合成：构建带引用优先级的观察列表、
通过 ``_stream_completion`` 流式生成答案、处理工具 JSON 直出时的重写与降级。
行为与搬迁前逐字一致，包括预算检查与用量记账。
"""
from __future__ import annotations

import json
import logging

from services.agent_runtime.execution import (
    mentions_tool_availability_denial,
    result_to_citations,
)
from services.agent_runtime.orchestrator import STATUS_UNCERTAIN, tool_result_summary
from services.agent_runtime.run.helpers import (
    _clean_completed_result_for_synthesis,
    _looks_like_tool_payload,
    _stream_completion,
)
from services.harness_plugins.rag_knowledge import KNOWLEDGE_SEARCH
from services.model_gateway.budget import check_budget
from services.model_gateway.call_control import ModelCallDenied


async def compose_answer(
    *,
    db,
    auth,
    run_id: str,
    question: str,
    limit: int,
    plan,
    outcomes,
    completed,
    failed,
    waiting_input,
    waiting,
    rag,
    chat_client,
    executed_tools,
    cited_results,
    answer_text: str,
    citations: list,
    final_result,
    snapshot_call,
    context_bill,
    chat_attachments,
    conversation_history,
    attachment_block,
    emit,
    on_event,
    mark_snapshot_dispatched,
):
    answer_from_rag = False
    # 纯知识检索计划（knowledge_search / kg_*）在没有可用合成模型时，
    # 工具返回的是证据载荷而不是回答。必须回到 RAG 插件生成同一份
    # 有引用的答案，与 /query 端点保持契约一致，也不能把原始 JSON
    # 当成最终回答推到界面。流式端点同时逐段推送答案。
    knowledge_steps = [
        step for step, outcome in zip(plan.steps, outcomes)
        if outcome.status == "completed"
        and (step.tool == KNOWLEDGE_SEARCH or step.tool.startswith("kg_"))
    ]
    knowledge_only = (
        bool(completed)
        and len(knowledge_steps) == len(completed)
        and rag is not None
        and chat_client is None
        and not any(
            isinstance(outcome.result, dict)
            and str(outcome.result.get("answer") or "").strip()
            for outcome in completed
        )
    )
    if knowledge_only:
        try:
            if on_event is not None:
                grounded = await rag.answer_streaming(
                    question, limit,
                    on_delta=lambda text: emit({
                        "type": "delta", "run_id": run_id, "text": text,
                    }),
                )
            else:
                grounded = rag.answer(question, limit)
            grounded_text = str(grounded.get("answer") or "")
            if grounded_text.strip():
                answer_text = grounded_text
                answer_from_rag = True
                citations = [
                    item for item in (grounded.get("citations") or [])
                    if isinstance(item, dict)
                ] or citations
        except ModelCallDenied:
            raise
        except Exception:
            logging.getLogger("ipx.agent").warning(
                "knowledge answer fallback failed", exc_info=True,
            )
    has_multiple_tool_outcomes = len(completed) > 1 or bool(failed)
    denies_executed_tool = bool(completed) and mentions_tool_availability_denial(answer_text)
    # A retrieval plugin already returns a grounded, cited answer. For other
    # tools, synthesize a user-facing response from all successful receipts
    # instead of exposing the last tool's raw JSON/stdout as the final answer.
    if (
        completed and (
            has_multiple_tool_outcomes
            or denies_executed_tool
            or not isinstance(final_result, dict)
            or "answer" not in final_result
        )
        and not waiting_input and not waiting and chat_client is not None
    ):
        try:
            check_budget(db, auth["tenant"], run_id=run_id)
            cited_step_ids = {step.step_id for step, _, _ in cited_results}
            step_observations = [
                {
                    "step_id": step.step_id,
                    "tool": step.tool,
                    "status": outcome.status,
                    "evidence_quality": (
                        "successful_with_citations"
                        if step.step_id in cited_step_ids
                        else "no_citations"
                        if outcome.status == "completed"
                        else "failed_or_incomplete"
                    ),
                    "citation_count": len(result_to_citations(outcome.result))
                    if outcome.status == "completed" else 0,
                    "citations": [
                        {
                            key: citation.get(key)
                            for key in (
                                "citation_index", "evidence_id", "source_type", "title", "url",
                                "source_url", "fetched_at", "published_at", "citation_status",
                                "document_id", "filename", "chunk_index",
                            )
                            if citation.get(key) is not None
                        }
                        for citation in result_to_citations(outcome.result)[:12]
                        if isinstance(citation, dict)
                    ] if outcome.status == "completed" else [],
                    "result": tool_result_summary(
                        _clean_completed_result_for_synthesis(outcome.result, executed_tools)
                        if outcome.status == "completed" else outcome.result,
                        limit=2400,
                    ),
                    "error": outcome.error,
                }
                for step, outcome in zip(plan.steps, outcomes)
                if outcome.status in {"completed", "failed", STATUS_UNCERTAIN}
            ]
            observations = sorted(
                step_observations,
                key=lambda item: 0 if item["step_id"] in cited_step_ids else 1,
            )
            observation_text = json.dumps(observations, ensure_ascii=False, default=str)[:12000]
            synthesis_messages = [
                {
                    "role": "system",
                    "content": (
                        "你是 IPX Agent。请根据当前用户问题和本次工具执行结果，给出清楚、直接的中文答复。"
                        "工具结果是事实来源；不要补造结果。若结果不完整，要明确指出限制。"
                        "多工具结果冲突时，优先采用 status=completed 且带 citations 的步骤作为事实依据；"
                        "成功步骤没有 citations 时，它不是已核验的证据，不得覆盖带引用的成功结果；"
                        "引用里 citation_status=search_result 的只核验到搜索摘要、正文尚未抓取，"
                        "涉及版本号、日期、金额等关键事实时要说明这一限制，不要声称已核验正文；"
                        "status=failed 或 failed_or_incomplete 的步骤只能作为限制说明，不能替代成功证据；"
                        "不得把某个工具没有结果改写成整个任务没有依据。"
                        "本轮工具清单和 status 是实际执行记录；任何 status=completed 的工具都已真实执行。"
                        "不得声称已成功执行的工具不可用、未提供或无法调用；应直接总结它返回的结果。"
                        "若成功工具的答案文本带有与执行清单冲突的否认句，完全忽略该句；不要引用、复述、纠正或解释它。"
                        "不要输出关于工具执行记录与工具文本是否矛盾的元说明。"
                        "说明搜索供应商或子引擎故障时，只能依据工具返回的 providers、failures、warnings 字段；"
                        "不得推测未被调用的供应商，也不得编造引擎超时、限流或解析错误。"
                        "若步骤失败或无结果，只能说明该步骤失败，不得把失败泛化成工具本身不存在。"
                        "保留有用的路径、数字和链接，不要输出原始 JSON。\n"
                        "格式要求：第一句先给结论；用短段落，并列项才用「-」列表且每项一句话；"
                        "不要输出 [web-001] 这类原始引用编号，来源由界面单独展示；"
                        "不要以“根据工具结果”“以下是”开头，也不要复述问题；路径和命令用行内代码。\n"
                        "结构化：并列维度达到三项及以上时按主题拆成「## 小标题 + 短列表」，"
                        "列表项写成「- **名称**：一句话说明」；字段对照（名称/版本/作用）用表格；"
                        "脚本、命令或示例代码放进标注语言的代码块。结论只写一次，不要整段复述工具原文。"
                    ),
                },
                *conversation_history,
                *([{"role": "user", "content": attachment_block}] if attachment_block else []),
                {
                    "role": "user",
                    "content": f"当前问题：\n{question}\n\n本次工具执行结果：\n{observation_text}",
                },
            ]
            # 工具结果回来后是新的一次模型调用：重新计量、重新留快照。
            synthesis_snapshot_id = await snapshot_call(
                synthesis_messages,
                phase="answer_after_tools",
                context_bill=context_bill,
                attachments=chat_attachments,
            )
            synthesis = await _stream_completion(
                chat_client,
                synthesis_messages,
                emit,
                temperature=0.2,
                max_tokens=2000,
                run_id=run_id,
            )
            mark_snapshot_dispatched(synthesis_snapshot_id, synthesis)
            if (synthesis.text or "").strip():
                answer_text = synthesis.text.strip()
            if _looks_like_tool_payload(answer_text):
                # 把工具原始 JSON 当答案等于没回答：重写一次，仍不合格就诚实降级。
                retry = await _stream_completion(
                    chat_client,
                    [
                        *synthesis_messages,
                        {"role": "assistant", "content": answer_text[:2000]},
                        {
                            "role": "user",
                            "content": (
                                "上一版直接输出了工具返回的原始 JSON。请用中文重写成给人看的结论："
                                "第一句给结论，再按主题列关键点；不要输出 JSON、字段名堆叠或工具原文。"
                            ),
                        },
                    ],
                    emit,
                    temperature=0.2,
                    max_tokens=1200,
                    run_id=run_id,
                )
                if (retry.text or "").strip() and not _looks_like_tool_payload(retry.text.strip()):
                    answer_text = retry.text.strip()
                elif _looks_like_tool_payload(answer_text):
                    # 仍然只有原始 JSON：给一段可读的降级说明，而不是把 JSON 当答案。
                    answer_text = (
                        "已完成本轮的本地文件检索与读取，但模型没有把结果整理成摘要。"
                        "展开上方「执行过程」可以查看每一步的原始输出，也可以重新生成一次。"
                    )
            if synthesis.prompt_tokens or synthesis.completion_tokens:
                from services.model_gateway.usage import record_usage

                record_usage(
                    db, auth["tenant"], "answer", model=synthesis.model,
                    prompt_tokens=synthesis.prompt_tokens,
                    completion_tokens=synthesis.completion_tokens,
                    latency_ms=synthesis.latency_ms, run_id=run_id,
                    details={"mode": "tool_synthesis"},
                )
        except ModelCallDenied:
            raise
        except Exception:
            # Tool execution already succeeded. Keep its inspectable result if
            # optional answer synthesis is unavailable or over budget.
            logging.getLogger("ipx.agent").warning("tool result synthesis failed", exc_info=True)
    return answer_text, citations, answer_from_rag
