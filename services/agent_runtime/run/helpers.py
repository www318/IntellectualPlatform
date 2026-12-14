"""Agent run 的模块级辅助函数与常量。

``docs/engineering/agent-run-split-plan.md`` 的 PR 1：纯搬迁。这些名字原先都在
``services/api/routers/agent.py`` 里，函数体逐字未改；``agent.py`` 仍然从这里
导入它自己的端点和外部调用方需要的名字。
"""
from __future__ import annotations

import json
import logging
import re
import time
import uuid
from dataclasses import asdict
from datetime import timedelta
from types import SimpleNamespace
from typing import Any, Awaitable, Callable

from fastapi import HTTPException

from services.agent_runtime.device_tools import online_device_ids
from services.agent_runtime.execution import strip_successful_tool_denials
from services.agent_runtime.orchestrator import PlanStep
from services.api import document_versions
from services.api.document_acl import visible_document_ids
from services.harness_kernel import (
    ExtensionPoint,
    Hook,
    HookKind,
    HookRegistry,
)

#: 一次运行最多可以在审批门上恢复多少次。每次恢复都需要一次人工批准，这个上限
#: 只用来防止“批准→再暂停→再批准”的死循环，不是授权范围的一部分。
MAX_RESUME_ROUNDS = 10

#: 恢复租约：抢占后执行期间持续续租；看门狗只处理租约过期的运行，因此这个值
#: 也是“API 崩溃后多久开始补偿”的上界。
RESUME_LEASE = timedelta(minutes=5)
RESUME_LEASE_SWEEP_SECONDS = 60
#: 工具调用期间的心跳间隔，必须明显小于租约，才能覆盖“单步跑得比租约还久”。
RESUME_HEARTBEAT_SECONDS = 45


WEB_TOOL_NAMES = {"web_search", "web_fetch", "web_research"}
BROWSER_TOOL_NAMES = {
    "web_browser_fetch", "web_browser_extract", "web_browser_navigate", "web_browser_interact",
}
WEB_GUIDANCE_TOOL_NAMES = {"web_guidance_search", "web_guidance_retrieve", "web_guidance_verify"}
WORKSPACE_TOOL_NAMES = {"workspace_write", "workspace_read", "workspace_list", "publish_artifact"}
# BRT-12：Browser QA 等角色读取 run 关联证据（browser-evidence/*）的内置工具。
ARTIFACT_TOOL_NAMES = {"artifact_list", "artifact_read"}
EDIT_TOOL_NAMES = {"local_write_file", "local_apply_patch"}


def _step_review_fields(
    step, outcome, verification_candidates: list[dict[str, Any]],
) -> tuple[str | None, str | None, list[dict[str, Any]]]:
    """Derive (purpose, verification_status, changed_files) for one step.

    The device never tells the server "this was a verification" unless the model
    passes ``purpose``; matching the command against the discovered candidates
    keeps the record correct even when the model omits it.
    """
    result = outcome.result if isinstance(outcome.result, dict) else {}
    changed: list[dict[str, Any]] = []
    purpose: str | None = None
    verification_status: str | None = None
    for item in result.get("changed_files") or []:
        if isinstance(item, dict) and item.get("path"):
            changed.append({
                "path": str(item["path"]),
                "backup_id": str(item.get("backup_id") or ""),
                "undo_basis": str(item.get("undo_basis") or "none"),
                "diff_ref": str(item.get("diff_ref") or ""),
            })
    if step.tool in EDIT_TOOL_NAMES and outcome.status == "completed":
        purpose = "edit"
        path = str(result.get("path") or "")
        if path:
            backup = str(result.get("backup") or result.get("backup_id") or "")
            entry = {
                "path": path,
                "backup_id": backup,
                "undo_basis": "backup" if backup else "none",
                "diff_ref": "",
            }
            existing = next((item for item in changed if item["path"] == path), None)
            if existing is not None:
                existing.update(entry)
            else:
                changed.append(entry)
    elif step.tool == "local_run_command":
        command = str(step.arguments.get("command") or "")
        explicit = str(step.arguments.get("purpose") or "") == "verification"
        matched = any(
            isinstance(item, dict) and str(item.get("command") or "") == command
            for item in verification_candidates
        )
        if explicit or matched:
            purpose = "verification"
            verification_status = (
                "passed"
                if result.get("ok") is True and not result.get("timed_out")
                else "failed"
            )
    return purpose, verification_status, changed


LOCAL_READ_TOOL_NAMES = {"local_list_dir", "local_read_file", "local_search_files"}

#: 回答“你能做什么”时用的能力说明。只描述本次真正绑定的工具，避免承诺没有的能力。
_TOOL_CAPABILITY_LABELS = {
    "knowledge_search": "检索已选知识库，并基于资料给出带引用的回答",
    "compare_versions": "对比同一文档的不同版本",
    "web_search": "搜索互联网",
    "web_fetch": "抓取并阅读指定网页",
    "web_research": "围绕一个主题做多轮网页研究",
    "workspace_read": "读取当前工作区文件",
    "workspace_list": "浏览工作区目录",
    "workspace_write": "写入或修改工作区文件（需要审批）",
    "publish_artifact": "把结果发布为交付物",
    "artifact_list": "查找本次运行产出的交付物与证据",
    "artifact_read": "读取文本证据内容做核对",
    "local_read_file": "读取你授权的本机文件",
    "local_list_dir": "浏览你授权的本机目录",
    "local_search_files": "搜索你授权的本机文件",
    "local_write_file": "修改本机文件（需要审批）",
    "local_apply_patch": "应用代码补丁（需要审批）",
    "local_run_command": "执行本机命令（需要审批）",
    "ask_user": "信息不足时先向你追问",
}


def _capability_brief(tools: list[dict[str, Any]]) -> str:
    """把绑定工具翻译成第一人称能力清单，供直答使用。"""
    names: list[str] = []
    for tool in tools or []:
        name = str(tool.get("name") or "").strip()
        if name and name not in names:
            names.append(name)
    lines = [f"- {_TOOL_CAPABILITY_LABELS.get(name, name)}" for name in names]
    body = "\n".join(lines) if lines else "- 直接回答一般问题"
    return (
        "用户正在询问你能做什么。请用第一人称简洁概括本次会话可用的能力，"
        "不要检索网页，也不要声称列表之外的能力：\n"
        f"{body}\n"
        "你还可以进行多轮对话，并展示执行过程、工具结果和引用来源。"
    )


def _clean_completed_result_for_synthesis(value: Any, executed_tools: list[str]) -> Any:
    """Remove stale availability disclaimers from completed tool answer fields."""
    if isinstance(value, dict):
        answer_fields = {"answer", "final_answer", "summary", "message", "response"}
        return {
            key: strip_successful_tool_denials(item, executed_tools)
            if key in answer_fields and isinstance(item, str)
            else _clean_completed_result_for_synthesis(item, executed_tools)
            for key, item in value.items()
        }
    if isinstance(value, list):
        return [_clean_completed_result_for_synthesis(item, executed_tools) for item in value]
    return value


#: “只调用 <工具名>” / “only use <tool>”。显式点名工具时，规划器只需要看见那一个：
#: 否则模型会自行加一步“先看看目录”，把用户真正要验证的调用挤掉。
_EXPLICIT_TOOL = re.compile(
    r"(?:只|仅)(?:调用|使用|用|执行)\s*([a-z][a-z0-9_-]{2,})"
    r"|only\s+(?:use|call|run)\s+([a-z][a-z0-9_-]{2,})",
    re.IGNORECASE,
)


def _explicit_tool_request(question: str, tools: list[dict]) -> list[str]:
    """工具名出现在“只调用 …”里时返回它；没有点名就返回空列表。"""
    known = {str(tool.get("name")) for tool in tools}
    requested: list[str] = []
    for match in _EXPLICIT_TOOL.finditer(question or ""):
        name = (match.group(1) or match.group(2) or "").lower()
        if name in known and name not in requested:
            requested.append(name)
    return requested


def _is_local_file_request(question: str) -> bool:
    """Keep explicit local-file tasks away from public-web research tools."""
    text = (question or "").lower()
    if "<workspace-files>" in text or any(word in text for word in ("知识库", "资料库", "网页", "互联网", "网上", "官网")):
        return False
    # 业务数据问题不是本机文件任务：避免"分析客户项目"被锁进 local_* 工具。
    if any(word in text for word in ("客户", "订单", "报表", "工单", "合同", "发票", "crm")):
        return False
    has_file_target = bool(re.search(r"[\w.-]+\.(?:txt|md|pdf|docx?|xlsx?|csv|json|ya?ml|py|ts|tsx|js|rs|go)\b", text))
    has_local_scope = any(word in text for word in ("工作区", "本地", "项目目录", "项目文件", "文件夹", "目录", "文件路径"))
    has_file_action = any(word in text for word in (
        "找出", "查找", "搜索", "列出", "读取", "打开", "查看", "扫描", "分析", "梳理",
        "总结", "介绍", "检查", "概览", "看下", "看一下",
        "find", "read", "list", "open", "analyze", "summarize", "overview",
    ))
    if has_file_action and (has_file_target or has_local_scope):
        return True
    # 点名了具体目录/工程名并在问"分析/结构/技术栈"：同样是本机文件任务。
    # 例："desktop分析项目" 之前会暴露整个业务工具池，模型因此规划出 CRM 报表。
    has_named_target = bool(re.search(r"[a-z][\w.-]{1,40}", text))
    project_words = ("项目", "代码", "目录", "结构", "工程", "仓库", "技术栈", "依赖", "模块", "架构")
    analysis_words = ("分析", "梳理", "总结", "介绍", "看看", "查看", "检查", "概览", "组成")
    return (
        has_named_target
        and any(word in text for word in project_words)
        and any(word in text for word in analysis_words)
    )


#: 回答被 max_tokens 截断时最多自动续写几次（再截断就明确告知用户）。
#: 推理型模型的思考 token 也计入预算，代码答案常见一次续写仍不够。
MAX_ANSWER_CONTINUATIONS = 2

#: 像文件的路径：有扩展名，且不是以 / 结尾的目录。
_FILE_PATH_RE = re.compile(r"\.[A-Za-z0-9]{1,8}$")


def _redirect_file_tool(step: "PlanStep", arguments: dict[str, Any], available: set[str]) -> None:
    """派发前修正"工具与参数不匹配"的明显错误。

    * 列目录拿到文件路径（占位符执行前才变成真实路径）→ 改读文件，
      否则只会得到 ``is not a directory``，整轮白跑；
    * 搜索工具把文件当搜索根 → 去掉 path，退回工作区根再按 query 搜索。
    """
    path = arguments.get("path")
    if not isinstance(path, str) or not _FILE_PATH_RE.search(path.strip()):
        return
    if step.tool == "local_list_dir":
        if "local_read_file" in available:
            step.tool = "local_read_file"
        return
    if step.tool == "local_search_files":
        # 搜索根必须是目录；用户真正想搜的是 query，不是这个文件。
        arguments.pop("path", None)


async def _stream_completion(
    chat_client: Any,
    messages: list[dict[str, Any]],
    emit: Callable[[dict[str, Any]], Awaitable[None]],
    *,
    temperature: float,
    max_tokens: int,
    run_id: str,
) -> Any:
    """流式调用模型：边生成边推 ``delta``，最后返回与 ``ChatResult`` 同形的结果。

    不支持 ``stream`` 的客户端退回一次性 ``complete``——测试替身与旧适配器不必
    实现流式。全量 ``answer`` 事件仍会随后发出，客户端用定稿覆盖增量文本。
    """
    from services.model_gateway.call_control import call_purpose

    stream = getattr(chat_client, "stream", None)
    if stream is None:
        with call_purpose("answer"):
            return chat_client.complete(messages, temperature=temperature, max_tokens=max_tokens)

    async def once(msgs: list[dict[str, Any]], budget: int) -> Any:
        started_once = time.monotonic()
        stats: dict[str, Any] = {}
        parts: list[str] = []
        with call_purpose("answer"):
            async for chunk in stream(
                msgs, temperature=temperature, max_tokens=budget, stats=stats
            ):
                if not chunk:
                    continue
                parts.append(chunk)
                await emit({"type": "delta", "run_id": run_id, "text": chunk})
        return SimpleNamespace(
            text="".join(parts),
            model=str(stats.get("model") or getattr(chat_client, "model", "") or ""),
            prompt_tokens=int(stats.get("prompt_tokens") or 0),
            completion_tokens=int(stats.get("completion_tokens") or 0),
            cached_input_tokens=int(stats.get("cached_input_tokens") or 0),
            reasoning_tokens=int(stats.get("reasoning_tokens") or 0),
            latency_ms=int(stats.get("latency_ms") or (time.monotonic() - started_once) * 1000),
            reasoning=str(stats.get("reasoning") or ""),
            finish_reason=str(stats.get("finish_reason") or ""),
        )

    result = await once(messages, max_tokens)
    # 撞上输出上限时代码块会被拦腰截断。先自动续写一次；仍截断就明确告知用户，
    # 不能把半段代码当成完整答案落库。
    continuations = 0
    while getattr(result, "finish_reason", "") == "length" and continuations < MAX_ANSWER_CONTINUATIONS:
        continuations += 1
        followup = [
            *messages,
            {"role": "assistant", "content": result.text},
            {
                "role": "user",
                "content": (
                    "上一条回答因输出长度上限被截断。请紧接着已输出的内容继续写完，"
                    "不要重复已有内容，也不要重新开头或重新解释。"
                ),
            },
        ]
        more = await once(followup, max_tokens)
        result = SimpleNamespace(
            **{
                **vars(result),
                "text": result.text + (more.text or ""),
                "prompt_tokens": result.prompt_tokens + getattr(more, "prompt_tokens", 0),
                "completion_tokens": result.completion_tokens + getattr(more, "completion_tokens", 0),
                "latency_ms": result.latency_ms + getattr(more, "latency_ms", 0),
                "finish_reason": getattr(more, "finish_reason", ""),
            }
        )
    if getattr(result, "finish_reason", "") == "length":
        result.text = (
            (result.text or "").rstrip()
            + "\n\n> 回答达到本次输出上限，内容被截断。可以回复「继续」让我接着写，或点击重新生成。"
        )
    return result


def _ensure_root_listing(plan: Any, question: str, tools: list[dict[str, Any]]) -> None:
    """本机文件任务至少先看一眼工作区根目录。

    模型有时直接去搜 ``package.json`` 之类通用文件，跳过了"目标目录是否存在"，
    最后得出"没有 engines 目录"的错误结论。根目录列表是唯一不会失败的观察，
    在计划里没有列目录时补一步。
    """
    if not _is_local_file_request(question):
        return
    tools_by_name = {str(tool.get("name")): tool for tool in tools}
    listing = tools_by_name.get("local_list_dir")
    if listing is None:
        return
    if any(step.tool == "local_list_dir" for step in plan.steps):
        return
    plan.steps.insert(
        0,
        PlanStep(
            step_id="root_listing",
            tool="local_list_dir",
            arguments={"path": ".", "__schema__": listing.get("input_schema") or {}},
            description="列出工作区根目录，确认目标目录是否存在",
            depends_on=[],
        ),
    )


def _looks_like_tool_payload(text: str) -> bool:
    """答案是不是把工具返回的原始 JSON 直接贴了出来。

    这类输出对用户没有信息量：字段名堆叠、没有结论，还常被截断成半段 JSON。
    """
    stripped = (text or "").strip()
    if not stripped:
        return False
    if not stripped.startswith(("{", "[")):
        return False
    markers = ('"content"', '"bytes"', '"results"', '"count"', '"entries"', '"path"')
    return any(marker in stripped for marker in markers)


def _is_code_change_request(question: str) -> bool:
    """Route explicit implementation requests to the coding role, not chat QA.

    Ignore attached file contents: source code may contain words like "create"
    or "update" that are not part of the user's request.
    """
    text = (question or "").split("<workspace-files>", 1)[0].lower()
    if any(word in text for word in ("知识库", "资料库", "网页搜索", "互联网", "网上")):
        return False
    has_action = any(word in text for word in (
        "创建", "新建", "生成", "编写", "实现", "修改", "修复", "重构",
        "添加", "补充", "更新", "写入", "删除", "create", "write", "edit",
        "implement", "fix", "refactor", "add", "update",
    ))
    has_code_target = bool(re.search(
        r"[\w.-]+\.(?:rs|py|ts|tsx|js|jsx|go|java|kt|swift|c|cc|cpp|h|hpp|html|css|sql)\b",
        text,
    )) or any(word in text for word in (
        "代码", "代码库", "项目", "文件", "函数", "算法", "脚本", "组件", "模块", "bug", "代码实现",
        "source file", "code", "function", "algorithm", "src/",
    ))
    return has_action and has_code_target


async def dispatch_approval(db, tenant_id: str, approval_id: str, run_id: str) -> None:
    """Hand a paused run's approval to the Temporal workflow that owns it.

    Without the workflow there is nothing to signal, so a dispatch failure is
    reported instead of promising a decision nobody can make.
    """
    row = db.execute(
        "SELECT execution_id, arguments_sha256 FROM tool_approvals WHERE id=? AND tenant_id=?",
        (approval_id, tenant_id),
    ).fetchone()
    if not row:
        return
    try:
        from services.approval_workflow.dispatch import start_approval_workflow

        await start_approval_workflow(
            approval_id, tenant_id, str(row["execution_id"]), str(row["arguments_sha256"])
        )
    except Exception as error:
        db.execute("UPDATE tool_approvals SET status='expired' WHERE id=?", (approval_id,))
        db.execute(
            "UPDATE tool_executions SET status='failed',error=?,completed_at=CURRENT_TIMESTAMP WHERE id=?",
            (f"approval dispatch failed: {error}"[:1000], row["execution_id"]),
        )
        db.execute("UPDATE agent_runs SET status=?,error=? WHERE id=?", ("failed", str(error)[:1000], run_id))
        db.commit()
        raise HTTPException(503, "Approval workflow is unavailable; the run was not dispatched") from error


def load_bound_tools(db, tenant_id: str, agent_id: str) -> list[dict]:
    """The tools bound to an Agent, in the shape the selector expects."""
    rows = db.execute(
        "SELECT t.id,t.name,t.version,t.description,t.input_schema_json,t.risk_level,t.transport,t.remote_name,"
        "t.server_id,b.requires_approval,s.endpoint_url FROM agent_tool_bindings b "
        "JOIN tool_definitions t ON t.id=b.tool_id AND t.tenant_id=b.tenant_id "
        "LEFT JOIN mcp_servers s ON s.id=t.server_id "
        "WHERE b.agent_id=? AND b.tenant_id=? AND b.enabled=TRUE AND t.enabled=TRUE ORDER BY t.name",
        (agent_id, tenant_id),
    ).fetchall()
    tools: list[dict[str, Any]] = []
    for row in rows:
        schema = json.loads(row["input_schema_json"])
        description = str(row["description"] or "")
        if row["name"] == "compare_versions":
            properties = schema.get("properties")
            if not isinstance(properties, dict):
                properties = {}
                schema["properties"] = properties
            if "document_id" in properties:
                properties["document_id"] = {
                    **properties["document_id"],
                    "description": "已知时填写文档 UUID；不要把中文标题或文件名放在此字段。",
                }
            if "filename" in properties:
                properties["filename"] = {
                    **properties["filename"],
                    "description": (
                        "文档的精确文件名，或文档正文中的唯一标题；例如用户说“采购制度”时，"
                        "可填写该标题，运行时会在当前知识库匹配实际文件名。"
                    ),
                }
            for field in ("from_version", "to_version"):
                if field in properties:
                    properties[field] = {
                        **properties[field],
                        "description": "正整数版本号；明确要求 v1 与 v2 时分别填写 1 和 2。",
                    }
            description += (
                " 参数规则：document_id 仅接受 UUID；用户给出中文文档标题时使用 filename，"
                "不要猜测文件名或将标题作为 UUID。"
            )
        tools.append({
            "id": row["id"], "name": row["name"], "version": row["version"],
            "description": description, "input_schema": schema,
            "risk_level": row["risk_level"], "transport": row["transport"],
            "remote_name": row["remote_name"], "server_id": row["server_id"],
            "endpoint_url": row["endpoint_url"], "requires_approval": bool(row["requires_approval"]),
            "enabled": True,
        })
    return tools


def agent_max_steps(db, agent_id: str) -> int:
    """Planner budget configured on the Agent (clamped by the planner itself)."""
    row = db.execute("SELECT max_steps FROM agent_definitions WHERE id=?", (agent_id,)).fetchone()
    try:
        return max(1, int(row["max_steps"])) if row else 6
    except (KeyError, IndexError, TypeError, ValueError):
        return 6


def _question_for_step(db, tenant_id: str, run_id: str, step_id: str):
    return db.execute(
        "SELECT id,question,options_json,status,answer FROM agent_run_questions "
        "WHERE tenant_id=? AND run_id=? AND step_id=? ORDER BY created_at DESC LIMIT 1",
        (tenant_id, run_id, step_id),
    ).fetchone()


def _open_question(
    db, tenant_id: str, run_id: str, step_id: str, arguments: dict,
) -> tuple[str, str, list[str], bool]:
    """Record the question a paused step is waiting for.

    Returns ``(question_id, question, options, created)``. The unique key on
    ``(tenant_id, run_id, step_id)`` makes a replayed plan reuse the same row
    instead of asking twice.
    """
    question = str(arguments.get("question") or "").strip()[:500]
    raw_options = arguments.get("options")
    options: list[str] = []
    if isinstance(raw_options, list):
        options = [str(item).strip()[:120] for item in raw_options if str(item).strip()][:4]
    question_id = str(uuid.uuid4())
    inserted = db.execute(
        "INSERT INTO agent_run_questions(id,tenant_id,run_id,step_id,question,options_json,status) "
        "VALUES(?,?,?,?,?,?,'pending') ON CONFLICT (tenant_id,run_id,step_id) DO NOTHING",
        (question_id, tenant_id, run_id, step_id, question, json.dumps(options, ensure_ascii=False)),
    ).rowcount
    db.commit()
    row = _question_for_step(db, tenant_id, run_id, step_id)
    if row is None:
        # The insert lost a race and the winner has not committed yet.
        return question_id, question, options, False
    return str(row["id"]), str(row["question"]), json.loads(row["options_json"] or "[]"), bool(inserted)


def _compare_versions_tool(db, auth, kb_id: str, arguments: dict) -> dict:
    """compare_versions 的实现：先定位用户有权看到的文档，再比对版本。

    Agent 通常拿不到文档 ID，所以支持按文件名定位；两者都没有时，如果知识库
    里只有一份文件存在多个版本，就默认用它。
    """
    try:
        target = document_versions.resolve_target(
            db, auth["tenant"], kb_id,
            document_id=str(arguments.get("document_id") or "").strip(),
            filename=str(arguments.get("filename") or "").strip(),
        )
    except document_versions.VersionNotFound as error:
        raise ValueError(str(error)) from error

    resolved_id = str(target["id"])
    if resolved_id not in visible_document_ids(db, auth["tenant"], auth["sub"], [resolved_id]):
        raise ValueError("document is not visible to this user")

    def _version(name: str) -> int | None:
        raw = arguments.get(name)
        if raw in (None, ""):
            return None
        try:
            return int(raw)
        except (TypeError, ValueError):
            raise ValueError(f"{name} must be an integer") from None

    try:
        return document_versions.tool_payload(
            db, auth["tenant"], resolved_id,
            _version("from_version"), _version("to_version"),
        )
    except document_versions.VersionNotFound as error:
        raise ValueError(str(error)) from error


def _available_device_tools(db, tenant_id: str, tools: list[dict]) -> list[dict]:
    """只暴露当前真的能跑的设备工具：设备在线且该设备已授权对应能力。"""
    device_tools = [tool for tool in tools if tool.get("transport") == "device"]
    if not device_tools:
        return tools
    online = online_device_ids(tenant_id) or set()
    if not online:
        return [tool for tool in tools if tool.get("transport") != "device"]
    rows = db.execute(
        "SELECT device_id,tool_name FROM device_capabilities WHERE tenant_id=? AND granted=TRUE",
        (tenant_id,),
    ).fetchall()
    available = {
        str(row["tool_name"]) for row in rows if str(row["device_id"]) in online
    }
    return [
        tool for tool in tools
        if tool.get("transport") != "device" or tool.get("name") in available
    ]


def resolve_run_model(
    db,
    tenant_id: str,
    requested: str | None,
    harness_config,
) -> str | None:
    """Which Model Profile answers this run.

    Priority: the profile the request asks for > the Agent's own binding > the
    Harness default (both already merged by ``resolve_harness``) > the platform
    default model. A profile of another tenant is rejected instead of ignored,
    so a wrong id never silently answers with a different model.
    """
    explicit = str(requested or "").strip()
    candidate = explicit or str(getattr(harness_config, "model_profile_id", "") or "").strip()
    if not candidate:
        return None
    try:
        row = db.execute(
            "SELECT p.enabled AS enabled FROM model_profiles p "
            "JOIN model_providers v ON v.id=p.provider_id AND v.tenant_id=p.tenant_id "
            "WHERE p.id=? AND p.tenant_id=?",
            (candidate, tenant_id),
        ).fetchone()
    except Exception:  # noqa: BLE001 - 模型目录不可用时退回平台默认模型
        return None
    if not row:
        if explicit:
            raise HTTPException(404, "Model profile not found")
        return None
    if not row["enabled"]:
        if explicit:
            raise HTTPException(400, "该模型已停用，无法用于本次对话")
        # 绑定指向一个停用的模型时退回平台默认模型，而不是让整个运行失败。
        return None
    return candidate


def stored_model_profile(row) -> str | None:
    """The Model Profile a stored run was created with."""
    try:
        raw = row["definition_snapshot"]
    except (IndexError, KeyError):
        return None
    if not raw:
        return None
    if isinstance(raw, str):
        try:
            raw = json.loads(raw)
        except ValueError:
            return None
    if not isinstance(raw, dict):
        return None
    value = str(raw.get("run_model_profile_id") or "").strip()
    return value or None


async def verify_answer_guidance(final_text: str, *, bundle, emit) -> None:
    """对回答中的 fenced code blocks 做一次静态检查。

    只在本次 run 触发过指南检索时执行；任何异常都只写一个 ``guidance.error``
    事件，不改变回答、状态或 HTTP 结果。
    """
    try:
        trace = getattr(bundle, "trace", None) or {}
        guidance = trace.get("guidance") or {}
        if not isinstance(guidance, dict) or guidance.get("triggered") is not True:
            return

        from services.guidance import checks

        blocks = checks.fenced_code_blocks(final_text or "")
        if not blocks:
            return
        report = checks.verify(
            blocks,
            environment="web",
            release_id=str(guidance.get("release_id") or trace.get("release_id") or ""),
        )
        if not report.findings:
            return

        findings = []
        for finding in report.findings[:100]:
            data = asdict(finding)
            data["excerpt"] = str(data.get("excerpt") or "")[:200]
            findings.append(data)
        await emit({
            "type": "guidance.verify",
            "release_id": report.release_id,
            "scanned": dict(report.scanned),
            "summary": dict(report.summary),
            "findings": findings,
        })
    except Exception as error:  # noqa: BLE001 - 检查失败不得影响 run
        try:
            await emit({
                "type": "guidance.error",
                "stage": "verify",
                "error_type": type(error).__name__,
            })
        except Exception:  # noqa: BLE001 - 连事件都写不进去时只能放弃
            pass


def _run_hook_registry(db, auth, run_id: str) -> HookRegistry:
    """本次 Run 的 Kernel 扩展点。

    默认只注册审计观察者：它记录工具边界，不能拒绝也不能改写参数，因此不会
    扩大执行权限。策略类 Hook 若要启用，必须由内核注册，并且只能进一步拒绝。
    """
    from services.api.audit_log import record_event
    from services.api.database import connect

    registry = HookRegistry()

    def audit(point: ExtensionPoint):
        def handler(payload) -> None:
            # Hook 审计使用独立短连接，不能污染 Run 控制面或并行工具步骤的事务。
            audit_db = None
            try:
                audit_db = connect(str(auth["tenant"]))
                record_event(
                    audit_db,
                    tenant_id=auth["tenant"],
                    user_id=auth["sub"] or None,
                    action=f"harness.{point.value}",
                    resource_type="harness_hook",
                    resource_id=str(payload.tool),
                    details={"run_id": str(payload.run_id), "step_id": str(payload.step_id)},
                )
                audit_db.commit()
            except Exception:
                # 审计失败不得让工具调用失败；观察者本身也必须保持隔离。
                logging.getLogger("ipx.agent").warning(
                    "kernel hook audit failed", exc_info=True,
                )
            finally:
                if audit_db is not None:
                    audit_db.close()
        return handler

    for point in (ExtensionPoint.TOOL_BEFORE_EXECUTE, ExtensionPoint.TOOL_AFTER_EXECUTE):
        registry.register(Hook(
            key=f"ipx.kernel.audit.{point.value}",
            point=point,
            kind=HookKind.OBSERVER,
            handler=audit(point),
        ))
    return registry


def _injected_context_extras(bundle) -> list[dict[str, Any]]:
    """E2E-06-04：把实际注入的规范/经验逐条转成快照条目。

    ``item_ref`` 用 convention id，回答"这次运行用了哪几条经验"。
    没有 ref 的条目（记忆、事实、技能）仍由分区计数表示，保持原快照体积。
    """
    from services.context_engine.bundle import estimate_tokens

    return [
        {
            "id": item.ref,
            "kind": "experience" if item.section == "experience" else "convention",
            "label": item.source,
            "status": "included",
            "reason_code": "",
            "estimated_tokens": estimate_tokens(item.text),
        }
        for item in getattr(bundle, "items", ())
        if getattr(item, "ref", "")
    ]
