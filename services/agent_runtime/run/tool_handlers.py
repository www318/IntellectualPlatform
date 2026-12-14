"""工具处理器与追问处理器工厂（拆分方案 PR 8）。

原 `execute_agent_run` 内的 `_workspace_tool`、`builtin_handler`、
`streaming_builtin_handler` 与 `question_handler`。闭包在构造时接收原来
捕获的局部变量，调用签名与行为保持不变。
"""
from __future__ import annotations

import base64
import json
import os
from typing import Any

from services.agent_runtime.mcp_client import call_ipx_tool
from services.agent_runtime.orchestrator import TransientToolError
from services.agent_runtime.run.helpers import (
    ARTIFACT_TOOL_NAMES,
    BROWSER_TOOL_NAMES,
    WEB_GUIDANCE_TOOL_NAMES,
    WEB_TOOL_NAMES,
    WORKSPACE_TOOL_NAMES,
    _compare_versions_tool,
    _open_question,
    _question_for_step,
)
from services.api.routers.common import is_admin
from services.harness_plugins.rag_knowledge import KNOWLEDGE_SEARCH
from services.harness_plugins.agent_native import is_plain_greeting
from services.knowledge_graph.tools import KG_TOOL_NAMES


def make_builtin_handlers(
    *,
    default_db,
    auth,
    agent_id: str,
    run_id: str,
    question: str,
    limit: int,
    emit,
    rag,
    conversation_history,
    hmac_secret: str | None,
    mcp_endpoint: str,
):
    guidance_tool_state: dict[str, int] = {"retrieve_count": 0}

    def _workspace_tool(tool_name: str, tool_arguments: dict, db=None) -> dict:
        """工作区与交付物：本地目录 + 对象存储，不经过 MCP。"""
        from services.artifacts import magic as artifact_magic
        from services.artifacts import store as artifact_store
        from services.workspace import store as workspace_store

        db = db or default_db
        workspace = workspace_store.ensure_workspace(db, auth["tenant"], auth["sub"], agent_id, run_id=run_id)
        if tool_name == "workspace_write":
            content = tool_arguments.get("content")
            if not isinstance(content, str):
                raise RuntimeError("workspace_write requires string content")
            payload = (base64.b64decode(content, validate=True)
                       if (tool_arguments.get("encoding") or "utf8") == "base64"
                       else content.encode("utf-8"))
            return workspace_store.write_file(db, workspace, str(tool_arguments.get("path") or ""), payload,
                                              append=bool(tool_arguments.get("append")))
        if tool_name == "workspace_read":
            return workspace_store.read_file(db, workspace, str(tool_arguments.get("path") or ""),
                                             max_bytes=tool_arguments.get("max_bytes"))
        if tool_name == "workspace_list":
            return workspace_store.list_files(db, workspace, str(tool_arguments.get("path") or ""))
        # publish_artifact：内容可以来自工作区文件，也可以是模型直接给出的正文。
        title = str(tool_arguments.get("name") or "").strip()
        relative = str(tool_arguments.get("path") or "").strip()
        inline = tool_arguments.get("content")
        if relative:
            stored = workspace_store.read_file(db, workspace, relative, max_bytes=artifact_store.max_bytes())
            if stored["truncated"]:
                raise RuntimeError("workspace file exceeds the artifact size limit")
            payload = (base64.b64decode(stored["content"]) if stored["encoding"] == "base64"
                       else stored["content"].encode("utf-8"))
            filename = os.path.basename(relative) or f"{title or 'artifact'}.txt"
            media_type = artifact_magic.media_type_for_filename(filename, tool_arguments.get("media_type") or "")
        elif isinstance(inline, str):
            payload = inline.encode("utf-8")
            filename = str(tool_arguments.get("filename") or f"{title or 'artifact'}.md")
            media_type = artifact_magic.media_type_for_filename(filename, tool_arguments.get("media_type") or "")
        else:
            raise RuntimeError("publish_artifact requires either path or content")
        return artifact_store.publish(
            db, auth["tenant"], auth["sub"], name=title, filename=filename, media_type=media_type,
            payload=payload, agent_id=agent_id, workspace_id=str(workspace["id"]), run_id=run_id,
        )

    async def builtin_handler(tool_name: str, tool_arguments: dict, db=None):
        """内置工具：知识检索、文档版本对比、互联网检索、Web 规范与工作区/交付物。"""
        db = db or default_db
        if tool_name in WEB_GUIDANCE_TOOL_NAMES:
            from services.guidance import tools as guidance_tools

            return await guidance_tools.run_tool(
                tool_name, tool_arguments,
                db=db, tenant_id=auth["tenant"], run_id=run_id, emit=emit,
                state=guidance_tool_state,
            )
        if tool_name in BROWSER_TOOL_NAMES:
            from services.agent_runtime.tools.browser.run_tool import run_tool as browser_run_tool

            return await browser_run_tool(
                tool_name, tool_arguments,
                db=db, tenant_id=auth["tenant"], user_id=auth.get("sub"),
            )
        if tool_name in WEB_TOOL_NAMES:
            from services.web_search.tools import run_tool

            return await run_tool(tool_name, tool_arguments)
        if tool_name in WORKSPACE_TOOL_NAMES:
            return _workspace_tool(tool_name, tool_arguments, db=db)
        if tool_name in ARTIFACT_TOOL_NAMES:
            # BRT-12：证据闭环的读取侧。权限模型与 /api/artifacts 完全一致
            # （租户隔离 + 属主/管理员可见），不新增数据平面。
            from services.artifacts import tools as artifact_tools

            return artifact_tools.run_tool(
                tool_name, tool_arguments,
                db=db, tenant_id=auth["tenant"], user_id=auth.get("sub"),
                can_read_all=is_admin(db, auth),
            )
        if tool_name in KG_TOOL_NAMES:
            from services.knowledge_graph.tools import run_tool as run_kg_tool

            return run_kg_tool(
                tool_name, tool_arguments,
                db=db, tenant_id=auth["tenant"], user_id=auth.get("sub"),
                knowledge_base_id=rag.kb_id if rag else None,
            )
        if tool_name == "compare_versions":
            if rag is None:
                raise RuntimeError("compare_versions requires a knowledge base")
            try:
                return _compare_versions_tool(db, auth, rag.kb_id, tool_arguments)
            except ValueError as error:
                # Document/version mismatch is deterministic; retrying it
                # cannot improve the arguments and only delays the answer.
                raise TransientToolError(str(error), "not_found") from error
        if tool_name != KNOWLEDGE_SEARCH:
            raise RuntimeError(f"Tool {tool_name} has no builtin implementation")
        if rag is None:
            raise RuntimeError("knowledge_search requires a knowledge base")
        current_question = str(tool_arguments.get("question") or question)
        retrieval_context = [item["content"] for item in conversation_history if item["role"] == "user"][-2:]
        retrieval_query = "\n".join([*retrieval_context, current_question])
        if mcp_endpoint:
            if not hmac_secret:
                raise RuntimeError("IPX_INTERNAL_HMAC_SECRET is required when MCP is enabled")
            payload = await call_ipx_tool(mcp_endpoint, auth["tenant"], auth["sub"], agent_id, hmac_secret, KNOWLEDGE_SEARCH, {
                "agent_id": agent_id, "knowledge_base_id": rag.kb_id,
                "query": retrieval_query, "limit": limit,
            })
            return {"answer": payload["answer"], "citations": payload["citations"]}
        return rag.answer(
            current_question, limit, retrieval_query=retrieval_query, db=db,
        )

    async def streaming_builtin_handler(tool_name: str, tool_arguments: dict, db=None):
        """The same builtin tools, but the answer arrives while it is written.

        Only the knowledge search streams: it is the one tool whose result is
        a long piece of prose the user is waiting to read. Everything else
        keeps the blocking behaviour.
        """
        if tool_name != KNOWLEDGE_SEARCH:
            return await builtin_handler(tool_name, tool_arguments, db=db)
        db = db or default_db
        if rag is None:
            raise RuntimeError("knowledge_search requires a knowledge base")
        current_question = str(tool_arguments.get("question") or question)
        retrieval_context = [item["content"] for item in conversation_history if item["role"] == "user"][-2:]
        retrieval_query = "\n".join([*retrieval_context, current_question])
        if mcp_endpoint:
            if not hmac_secret:
                raise RuntimeError("IPX_INTERNAL_HMAC_SECRET is required when MCP is enabled")
            payload = await call_ipx_tool(
                mcp_endpoint, auth["tenant"], auth["sub"], agent_id, hmac_secret, KNOWLEDGE_SEARCH,
                {
                    "agent_id": agent_id, "knowledge_base_id": rag.kb_id,
                    "query": retrieval_query, "limit": limit,
                },
                on_progress=lambda text: emit({"type": "delta", "run_id": run_id, "text": text}),
            )
            return {"answer": payload["answer"], "citations": payload["citations"]}
        return await rag.answer_streaming(
            current_question, limit, retrieval_query=retrieval_query,
            on_delta=lambda text: emit({"type": "delta", "run_id": run_id, "text": text}),
            db=db,
        )

    return builtin_handler, streaming_builtin_handler


def make_question_handler(*, default_db, auth, run_id: str, question: str, emit):
    async def question_handler(
        step, arguments: dict[str, Any], db=None,
    ) -> dict[str, Any]:
        """Answer an ``ask_user`` step from the recorded question.

        On the first execution there is no answer yet: the question is
        persisted and the run pauses. On resume the same step is replayed and
        this handler returns the stored answer as its tool result.
        """
        db = db or default_db

        # Small talk never needs clarification. LLM planners occasionally ignore
        # the prompt rule and turn a greeting into ask_user(question="hello"),
        # which leaves the user's chat parked in waiting_input indefinitely.
        if is_plain_greeting(question):
            return {
                "question": question,
                "answer": "你好！我是 IPX Agent，可以回答问题或协助你处理项目任务。",
                "answered": True,
            }

        row = _question_for_step(db, auth["tenant"], run_id, step.step_id)
        created = False
        question_id = ""
        question_text = str(arguments.get("question") or "").strip()[:500]
        options: list[str] = []
        if row is None:
            question_id, question_text, options, created = _open_question(
                db, auth["tenant"], run_id, step.step_id, arguments,
            )
            row = _question_for_step(db, auth["tenant"], run_id, step.step_id)
        if row is not None:
            question_id = str(row["id"])
            question_text = str(row["question"])
            raw_options = row["options_json"]
            options = raw_options if isinstance(raw_options, list) else json.loads(raw_options or "[]")
            if str(row["status"]) == "answered":
                return {
                    "question": question_text,
                    "answer": str(row["answer"]),
                    "answered": True,
                }
        if created:
            try:
                from services.api.push import notify_question_created

                notify_question_created(
                    db,
                    tenant_id=auth["tenant"],
                    user_id=auth["sub"],
                    run_id=run_id,
                    question_id=question_id,
                    question=question_text,
                )
            except Exception:
                # A notification must never turn a question into a failed step.
                pass
        await emit({
            "type": "question",
            "run_id": run_id,
            "question_id": question_id,
            "step_id": step.step_id,
            "question": question_text,
            "options": options,
        })
        raise TransientToolError(question_text, "question_required", question_id=question_id)

    return question_handler
