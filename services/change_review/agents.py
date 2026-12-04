"""四个专业审查 Agent 与最终 Reviewer 的提示词和输出解析。

每个 Agent 只看自己职责相关的 Diff；只读，不提供任何修改类工具。
"""
from __future__ import annotations

import json
from typing import Any

from services.change_review.planner import AgentTask
from services.change_review.schemas import CATEGORIES, SEVERITIES

SYSTEM_PROMPTS = {
    "code": (
        "你是 Code Review Agent。只报告本次 Diff 中真实存在的逻辑错误、边界条件、异常处理、"
        "并发安全、资源释放和 API 契约问题。不要报告代码风格。每条 Finding 必须有 file_path、"
        "start_line、引用 Diff 中的 quote、severity、confidence 和 recommendation。"
        f"category 只能取 {sorted(CATEGORIES)}，severity 只能取 {sorted(SEVERITIES)}。"
        '输出严格 JSON：{"findings":[...],"summary":"..."}。没有问题时 findings 为空数组。'
    ),
    "security": (
        "你是 Security Review Agent。只报告权限绕过、租户隔离、注入、SSRF、敏感信息泄露、"
        "不安全文件操作和工具权限过大。注意：缺少显式租户条件不等于漏洞，可能存在 RLS 或 Repository 层保护，"
        "此时应降低 confidence 并说明需要人工复核。不要凭空编造行号或证据。"
        '输出严格 JSON：{"findings":[...],"summary":"..."}。'
    ),
    "test": (
        "你是 Test Review Agent。检查本次变更是否缺少关键测试：异常路径、边界条件、权限拒绝、"
        "超时、重复调用、并发与失败回传。不要只看覆盖率数字；没有证据时给出 TEST_COVERAGE 类 Finding "
        "并标明需要人工复核。"
        '输出严格 JSON：{"findings":[...],"summary":"..."}。'
    ),
    "architecture": (
        "你是 Architecture Review Agent。检查模块边界、循环依赖、绕过统一 Run/Tool Policy、"
        "重复实现已有能力、破坏 API 或数据库迁移规范的问题。只根据提供的 Diff 判断，"
        "不确定时降低 confidence。"
        '输出严格 JSON：{"findings":[...],"summary":"..."}。'
    ),
    "reviewer": (
        "你是 Reviewer Agent。你会收到多个 Agent 的 Finding 和确定性证据验证结果。"
        "合并重复问题、指出互相矛盾的判断、降低证据不足的风险等级；无法确认的保留为 needs human review，"
        "不要直接删除。输出严格 JSON：{\"findings\":[...],\"summary\":\"...\"}。"
    ),
}


def build_messages(task: AgentTask, digest: dict[str, Any]) -> list[dict[str, str]]:
    lines = [
        f"分支：{digest.get('branch') or '(unknown)'}",
        f"审查角色：{task.role}",
        f"本次审阅文件（{len(task.files)}）：",
    ]
    for item in task.files:
        lines.append(
            f"\n--- {item.get('path')} ({item.get('status') or 'modified'}, "
            f"+{item.get('additions') or 0} -{item.get('deletions') or 0})\n"
            + (str(item.get("diff") or "")[:8000] or "(无可用 Diff)")
        )
    return [
        {"role": "system", "content": SYSTEM_PROMPTS[task.role]},
        {"role": "user", "content": "\n".join(lines)},
    ]


def reviewer_messages(findings: list[dict[str, Any]]) -> list[dict[str, str]]:
    return [
        {"role": "system", "content": SYSTEM_PROMPTS["reviewer"]},
        {
            "role": "user",
            "content": "待复核 Finding：\n" + json.dumps(findings, ensure_ascii=False, indent=2)[:24000],
        },
    ]
