"""运行上下文装配阶段（拆分方案 PR 7）。

原 `execute_agent_run` 中“显式记忆 → 能力/技能解析与固化 → 上下文 bundle
→ 账单与装配事件”这一段。异步的原因是事件要走 `emit` 先落库再推流。
"""
from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Any


@dataclass
class BundleStage:
    explicit_memories: int
    capability_snapshot: dict[str, Any]
    bundle: Any
    context_bill: dict[str, Any]
    planner_context: str


async def prepare_bundle(
    db,
    *,
    auth,
    agent_id: str,
    conversation_id: str,
    run_id: str,
    question: str,
    project_id: str | None,
    harness_kind: str,
    skill_selection: Any,
    chat_client: Any,
    chat_attachments: Any,
    emit,
) -> BundleStage:
    from services.agent_runtime.capabilities import resolve_capabilities, snapshot_payload
    from services.agent_runtime.memory import remember_from_question
    from services.context_engine.attachments import merge_into_bill
    from services.context_engine.bundle import build_context

    # 本次 run 已落库的显式记忆数：收尾的 LLM 提取与它重复时会跳过。
    explicit_memories = remember_from_question(
        db, auth["tenant"], auth["sub"], agent_id, conversation_id, run_id, question,
    )
    # 技能选择：auto 沿用词项匹配，explicit 只加载选中技能，off 本轮不加载。
    if hasattr(skill_selection, "model_dump"):
        skill_selection = skill_selection.model_dump()
    skill_selection = skill_selection or {
        "mode": "auto", "skill_ids": [], "skill_versions": {}, "limit": 2,
    }
    capability_snapshot = resolve_capabilities(
        db, auth["tenant"], auth["sub"], agent_id=agent_id,
        question=question, selection=skill_selection, project_id=project_id,
    )
    # G21：run 启动时把能力解析固化成不可变快照，供事后追溯
    # “这次 Run 用的哪个技能版本、为什么某个工具不可用”。
    db.execute(
        "UPDATE agent_runs SET capability_snapshot_json=? WHERE id=? AND tenant_id=?",
        (
            json.dumps(
                snapshot_payload(capability_snapshot, harness=harness_kind),
                ensure_ascii=False, default=str,
            ),
            run_id, auth["tenant"],
        ),
    )
    # Do not keep this row lock open for the whole run. RunLease renews its
    # lease on a short-lived second connection; an uncommitted UPDATE here
    # makes that renewal wait on this transaction, while the main loop waits
    # on the renewal at the next event or step boundary (a self-deadlock).
    # The capability snapshot is an independent, durable fact, so commit it
    # before the bundle continues emitting events and before any tool starts.
    db.commit()
    # 规划阶段就要看到规范、偏好与事实：否则规划器会规划出违反企业规范的步骤，
    # 而用户只能从最终答案里发现「模型不知道我们的约定」。
    bundle = build_context(
        db, auth["tenant"], question, auth["sub"], agent_id,
        # E2E-06-04：项目级经验只注入到该项目的运行。
        project_id=project_id,
        skill_selection=skill_selection,
        # Use the exact resolved list (including pinned version bodies) that
        # was written to the run capability snapshot above.
        resolved_skills=capability_snapshot["skills"]["selected_skills"],
        # 预算折算需要知道本次实际模型；未知模型由 bundle 用保守默认值。
        model=getattr(chat_client, "model", None),
    )
    skills_snapshot = capability_snapshot["skills"]
    await emit({
        "type": "skill_selection_resolved",
        "mode": skills_snapshot["mode"],
        "enabled": skills_snapshot["enabled"],
        "selected": skills_snapshot["selected"],
        "skills": [
            {
                "id": skill["id"], "name": skill["name"], "version": skill["version"],
                "content_digest": skill["content_digest"], "truncated": skill["truncated"],
            }
            for skill in skills_snapshot["selected_skills"]
        ],
        "reasons": skills_snapshot["reasons"],
    })
    await emit({
        "type": "capabilities_resolved",
        "generated_at": capability_snapshot["generated_at"],
        "summary": capability_snapshot["summary"],
        "tools": [
            {
                "name": tool["name"], "status": tool["status"],
                "reasons": [reason["code"] for reason in tool["reasons"]],
            }
            for tool in capability_snapshot["tools"]
        ],
    })
    # 指南检索的可解释信息写入 run_events；事件只带元数据，不带指南正文。
    guidance_trace = bundle.trace.get("guidance")
    if guidance_trace:
        guidance_fields = {
            key: guidance_trace[key]
            for key in (
                "triggered", "score", "reasons", "technologies", "environment",
                "release_id", "slugs", "scores", "chars", "truncated", "reason",
            )
            if key in guidance_trace
        }
        await emit({"type": "guidance.trigger", **guidance_fields})
        if "slugs" in guidance_trace or guidance_trace.get("reason") in {"no_match", "no_release"}:
            await emit({"type": "guidance.search", **guidance_fields})
    # 上下文账单进事件流：每段条数、估算 token、预算、省略数与命中理由。
    # 用户据此能回答「模型为什么没看到某条规范」，刷新后仍然可查。
    # coverage=bundle_only：这只是自动装配的分区统计，不是整次模型请求用量。
    context_bill = merge_into_bill(bundle.bill(), chat_attachments)
    await emit({"type": "context.bill", **context_bill})
    return BundleStage(
        explicit_memories=explicit_memories,
        capability_snapshot=capability_snapshot,
        bundle=bundle,
        context_bill=context_bill,
        planner_context=bundle.prompt_text(),
    )
