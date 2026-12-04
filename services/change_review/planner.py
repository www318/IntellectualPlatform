"""Supervisor 的确定性任务规划：按文件类型决定启用哪些专业 Agent。

模型不做调度决策。跳过某个角色必须给出原因，最终报告不能声称「全量审查」。
"""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from typing import Any


@dataclass
class AgentTask:
    role: str
    files: list[dict[str, Any]] = field(default_factory=list)
    reason: str = ""


@dataclass
class SkippedAgent:
    role: str
    reason: str


ROLE_FILES = {
    "code": {".py", ".rs", ".ts", ".tsx", ".js", ".jsx", ".go", ".java", ".sql", ".sh"},
    "security": {".py", ".rs", ".ts", ".tsx", ".js", ".jsx", ".go", ".java", ".sql", ".sh", ".yaml", ".yml", ".json"},
    "test": {".py", ".rs", ".ts", ".tsx", ".js", ".jsx", ".go", ".java"},
    "architecture": {".py", ".rs", ".ts", ".tsx", ".js", ".jsx", ".go", ".java", ".sql"},
}


def _suffix(path: str) -> str:
    return os.path.splitext(path)[1].lower()


def _is_test(path: str) -> bool:
    lowered = path.lower()
    return "test" in lowered or "spec" in lowered


def plan_tasks(
    digest: dict[str, Any],
    options: dict[str, Any] | None = None,
) -> tuple[list[AgentTask], list[SkippedAgent]]:
    options = options or {}
    files = [item for item in digest.get("files", []) if isinstance(item, dict)]
    max_files = max(1, min(200, int(options.get("max_files_per_agent") or 50)))
    enabled = {
        "code": options.get("include_code", True) is not False,
        "security": options.get("include_security", True) is not False,
        "test": options.get("include_test", True) is not False,
        "architecture": options.get("include_architecture", True) is not False,
    }
    tasks: list[AgentTask] = []
    skipped: list[SkippedAgent] = []

    for role in ("code", "security", "test", "architecture"):
        if not enabled[role]:
            skipped.append(SkippedAgent(role, "用户在审查选项中未启用"))
            continue
        selected = [item for item in files if _suffix(str(item.get("path") or "")) in ROLE_FILES[role]]
        if role == "test":
            selected = [
                item
                for item in selected
                if _is_test(str(item.get("path") or ""))
                or any(_is_test(str(other.get("path") or "")) for other in files)
            ]
        if not selected:
            skipped.append(SkippedAgent(role, "变更中没有该角色可审查的文件类型"))
            continue
        tasks.append(AgentTask(role=role, files=selected[:max_files], reason=f"匹配 {len(selected)} 个文件"))
    return tasks, skipped
