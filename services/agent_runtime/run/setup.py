"""运行前的沙箱、策略与工具可见性解析（拆分方案 PR 4）。

原来这三段内联在 ``execute_agent_run`` 里（约 361–468 行）：解析 sandbox profile 与
委派深度、normalize/收紧策略、从绑定里过滤出规划器可见的工具。它们不产生事件，
只读数据库与请求，拒绝对应在原位置的 ``HTTPException``。行为逐字保留。
"""
from __future__ import annotations

from typing import Any

from fastapi import HTTPException

from services.agent_runtime.run.helpers import (
    EDIT_TOOL_NAMES,
    LOCAL_READ_TOOL_NAMES,
    WEB_TOOL_NAMES,
    _available_device_tools,
    _explicit_tool_request,
    _is_local_file_request,
    load_bound_tools,
)
from services.agent_runtime.tool_policy import (
    WORKTREE_APPROVAL_TOOL_NAMES,
    apply_sandbox,
    filter_tools,
    normalize_policy,
)
from services.harness_plugins.rag_knowledge import is_knowledge_tool


def resolve_sandbox(existing, sandbox_profile: str | None, delegation_depth: int | None) -> tuple[str, int]:
    """生效的 sandbox profile 与委派深度。

    A delegated child is always restricted, and a stored run keeps the profile
    it was created with. The policy is clamped again here so a resumed run
    cannot shed its sandbox.
    """
    profile = (existing["sandbox_profile"] if existing else sandbox_profile) or "standard"
    profile = str(profile).strip().lower()
    if profile not in {"standard", "restricted"}:
        raise HTTPException(422, "Unknown sandbox profile")
    depth = int(existing["delegation_depth"]) if existing else int(delegation_depth or 0)
    if not 0 <= depth <= 4:
        raise HTTPException(422, "Delegation depth is out of range")
    return profile, depth


def resolve_policy(
    tool_policy: dict[str, Any] | None,
    existing,
    profile: str,
    mode: str,
) -> tuple[dict[str, Any], tuple[str, ...]]:
    """Normalise the requested policy, clamp it to the sandbox, tighten read_only."""
    policy = normalize_policy(
        (tool_policy or {}).get("allowed_tools")
        if tool_policy is not None
        else (existing["allowed_tools"] if existing else []),
        (tool_policy or {}).get("max_risk_level")
        if tool_policy is not None
        else (existing["max_risk_level"] if existing else "CRITICAL"),
        bool((tool_policy or {}).get("exclude_approval_required")) if tool_policy is not None else False,
    )
    policy = apply_sandbox(policy, profile)
    # 子 run 的禁止清单必须独立保存：只读模式会用 normalize_policy 重建字典。
    disallowed_tools = tuple(policy.get("disallowed_tools") or ())
    if mode == "read_only":
        # 只读模式只收紧权限：低风险上限 + 排除需审批工具，不触碰租户边界。
        policy = normalize_policy(policy["allowed_tools"], "LOW", True)
    return policy, disallowed_tools


def resolve_tools(
    db,
    *,
    tenant_id: str,
    agent_id: str,
    question: str,
    mode: str,
    policy: dict[str, Any],
    disallowed_tools: tuple[str, ...],
    knowledge_enabled: bool,
    external_harness: bool,
    text_only: bool,
    coding_request: bool,
    worktree_scoped: bool,
) -> list[dict[str, Any]]:
    """The tool catalogue the planner may see for this run.

    Layers, in the original order: bindings + policy, web search availability,
    device availability, coding-task narrowing, explicit tool requests,
    local-file narrowing, knowledge gating, and removing ``knowledge_base_id``
    from the visible schema (the RAG plugin fills the real value).
    """
    bound_tools = filter_tools(
        load_bound_tools(db, tenant_id, agent_id),
        policy["allowed_tools"], policy["max_risk_level"], policy["exclude_approval_required"],
        disallowed_tools,
        # Worktree-scoped runs get the two file writers at HIGH risk: the
        # server-owned Files Scope authorizes every path and records the
        # decision, while shell/computer/browser HIGH tools stay filtered out.
        allow_high_risk_names=(
            {"local_write_file", "local_apply_patch"} if worktree_scoped else ()
        ),
        allow_approval_required_names=(
            WORKTREE_APPROVAL_TOOL_NAMES if worktree_scoped else ()
        ),
    )
    # 互联网工具常驻注册，但未启用时不让规划器看见：否则模型会规划出必然
    # 失败的一步，用户只看到「工具报错」而不是「功能未开启」。
    from services.web_search.config import web_search_enabled

    if not web_search_enabled():
        bound_tools = [tool for tool in bound_tools if tool.get("name") not in WEB_TOOL_NAMES]
    # 设备工具只有在“在线且已授权该能力”时才让规划器看见。否则模型会规划出
    # 必然 404 的一步；命令执行尤其不能在没有设备时被选中。
    bound_tools = [] if text_only else _available_device_tools(db, tenant_id, bound_tools)
    if coding_request:
        if mode == "read_only":
            raise HTTPException(409, "这是代码修改任务，但当前权限模式为只读。请切换到默认审批或自动执行后重试。")
        # 不按 Agent 名称放行：团队成员可以是用户自建的 Backend / Test Agent，
        # 强制回退到内置 Workspace Coder 会让多 Agent 开发无法成立。以实际绑定的
        # 本机代码读写工具为准，缺任一工具仍在下面拒绝。
        # The conversation is attached to the user's desktop project. Do not
        # expose the server-side Agent workspace writers for this request.
        local_coding_tools = LOCAL_READ_TOOL_NAMES | EDIT_TOOL_NAMES | {"local_run_command", "ask_user"}
        bound_tools = [tool for tool in bound_tools if str(tool.get("name")) in local_coding_tools]
        available_names = {str(tool.get("name")) for tool in bound_tools}
        required_local_tools = {"local_list_dir", "local_read_file", "local_write_file", "local_apply_patch"}
        missing_local_tools = sorted(required_local_tools - available_names)
        if missing_local_tools:
            raise HTTPException(
                409,
                "当前 Agent 没有完整的本机代码读写能力。请确认桌面设备在线，并在该 Agent 的工具绑定中启用 "
                "local_list_dir、local_read_file、local_write_file、local_apply_patch；"
                "写入和补丁操作仍会按权限模式进入审批。缺少：" + ", ".join(missing_local_tools),
            )
    explicit_tools = _explicit_tool_request(question, bound_tools)
    if explicit_tools:
        # 用户点名了工具：规划器只看得到它，避免“先列目录再读文件”把真正要跑的
        # 那一步挤成依赖失败的跳过项。
        bound_tools = [tool for tool in bound_tools if tool.get("name") in explicit_tools]
    elif not text_only and not coding_request and _is_local_file_request(question):
        # 只读文件请求收窄到读取工具；编码任务已经在上面确认过写能力，
        # 不能再被这里降级成只读，否则规划器永远看不到 local_write_file。
        available_local_reads = {tool.get("name") for tool in bound_tools} & LOCAL_READ_TOOL_NAMES
        if not available_local_reads:
            raise HTTPException(
                409,
                "这是本机工作区文件任务，但当前 Agent 没有可用的本地文件工具。"
                "请连接桌面设备并授权 local_list_dir、local_read_file 或 local_search_files，"
                "并在 Knowledge Assistant 的工具绑定中启用；"
                "也可以先在编辑器打开文件并附加到对话。",
            )
        # Desktop workspace requests must never silently fall back to public web
        # search or the separate server-side Agent workspace.
        bound_tools = [tool for tool in bound_tools if tool.get("name") in LOCAL_READ_TOOL_NAMES]
    if not knowledge_enabled:
        # 未装配 RAG 插件时不把知识类工具交给规划器：否则会规划出必然失败的一步。
        bound_tools = [
            tool for tool in bound_tools if not is_knowledge_tool(tool.get("name"))
        ]
    if knowledge_enabled:
        # 本次运行的知识库是固定的，规划器不需要（也不该）猜 knowledge_base_id。
        # 把它从规划器看到的 schema 里去掉，真实值由 RAG 插件在 prepare_plan 写入。
        for tool in bound_tools:
            schema = dict(tool.get("input_schema") or {})
            properties = dict(schema.get("properties") or {})
            if "knowledge_base_id" not in properties:
                continue
            properties.pop("knowledge_base_id", None)
            schema["properties"] = properties
            schema["required"] = [
                name for name in schema.get("required", []) if name != "knowledge_base_id"
            ]
            tool["input_schema"] = schema
    if not bound_tools and not external_harness and not text_only:
        raise HTTPException(403, "No tool is allowed by this run policy")
    return bound_tools
