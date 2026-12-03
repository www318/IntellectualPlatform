"""Canonical approval snapshots and risk decisions used by MCP dispatch."""
from __future__ import annotations

import hashlib
import json

RISK_LEVELS = {"LOW", "MEDIUM", "HIGH", "CRITICAL"}


def canonical_arguments(arguments: dict) -> str:
    return json.dumps(arguments, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False)


def snapshot_digest(tenant_id: str, user_id: str, agent_id: str, tool_id: str, tool_name: str, arguments: dict) -> str:
    # Ids arrive as str from SQLite and as uuid.UUID from PostgreSQL rows, so
    # they are normalised here: the digest is compared between the request and
    # the approval decision, and both sides must serialise identically.
    snapshot = {
        "tenant_id": str(tenant_id), "user_id": str(user_id), "agent_id": str(agent_id),
        "tool_id": str(tool_id), "tool_name": str(tool_name), "arguments": arguments,
    }
    return hashlib.sha256(canonical_arguments(snapshot).encode()).hexdigest()


PERMISSION_MODES = {"default", "auto", "read_only"}


def is_self_approvable_device_tool(tool_name: str, transport: str | None) -> bool:
    """同一个人确认自己电脑上的动作：受控命令、写文件与 Computer Use。

    这些工具的审批请求会落到发起人自己身上，因为产品路径就是“我在手机上
    确认自己电脑上的操作”，而不是让另一名管理员替我看屏幕。
    """
    name = str(tool_name or "")
    return str(transport or "") == "device" and (
        name in {"local_run_command", "local_write_file", "local_apply_patch"}
        or name.startswith("computer_")
    )


def needs_approval(
    risk_level: str,
    binding_requires_approval: bool,
    permission_mode: str = "default",
) -> bool:
    """Whether a tool call must pause for a human decision.

    ``permission_mode`` only ever relaxes the approval gate; the tool allowlist,
    risk ceiling and tenant boundary are enforced elsewhere and stay unchanged.
    ``read_only`` runs never reach this point with a non-LOW tool: the executor
    rejects those before the approval check.
    """
    if risk_level not in RISK_LEVELS:
        raise ValueError("Unknown tool risk level")
    mode = (permission_mode or "default").strip().lower()
    if mode not in PERMISSION_MODES:
        raise ValueError(f"Unknown permission mode: {permission_mode}")
    if mode == "read_only":
        return False
    if mode == "auto":
        # 自动执行只放宽风险默认值；显式 requires_approval 仍然是硬约束。
        return risk_level == "CRITICAL" or binding_requires_approval
    return risk_level in {"HIGH", "CRITICAL"} or binding_requires_approval
