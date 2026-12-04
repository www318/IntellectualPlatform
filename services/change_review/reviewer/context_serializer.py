"""上下文快照序列化：规范 JSON + 敏感信息纵深防御。

- 快照内容来自 Agent 输出与 Diff 快照，一律按**不可信数据**处理：只做字面
  载荷，不做任何指令解释，不拼接执行；
- 序列化前对文本字段做凭据脱敏（与 change_reviews.py 同源规则，独立实现
  以避免 change_review → api.routers 的反向依赖）；
- 输出键序稳定（sort_keys），供指纹计算。
"""
from __future__ import annotations

import json
import re
from typing import Any

from services.change_review.reviewer.models import ReviewerContext

REDACTED = "[REDACTED: potential credential]"
_TOKEN_RE = re.compile(
    r"\b(akia[a-z0-9]{16}|sk-[a-z0-9_-]{16,}|gh[pousr]_[a-z0-9]{16,}|"
    r"github_pat_[a-z0-9_]{16,}|xox[baprs]-[a-z0-9-]{16,})\b",
    re.I,
)
_ASSIGNMENT_RE = re.compile(
    r"(api[_-]?key|secret|token|password|passwd|private_key|access_key)\s*[:=]\s*"
    r"['\"]?([^'\"\s]{8,})",
    re.I,
)
_TEXT_KEYS = {
    "title", "description", "reasoning", "recommendation", "quote",
    "resolutionReason", "summary",
}


def _secret_line(line: str) -> bool:
    if "-----begin" in line.lower() and "private key-----" in line.lower():
        return True
    if _TOKEN_RE.search(line):
        return True
    match = _ASSIGNMENT_RE.search(line)
    if not match:
        return False
    value = match.group(2)
    if value.lower() in {"changeme", "placeholder", "example"}:
        return False
    return not value.startswith(("${", "{{"))


def redact_text(text: str) -> str:
    if not text:
        return text
    if "\n" in text:
        return "\n".join(
            REDACTED if _secret_line(line) else line for line in text.splitlines()
        )
    return REDACTED if _secret_line(text) else text


def _redact_value(key: str, value: Any) -> Any:
    if isinstance(value, str) and key in _TEXT_KEYS:
        return redact_text(value)
    if isinstance(value, dict):
        return {k: _redact_value(k, v) for k, v in value.items()}
    if isinstance(value, list):
        return [_redact_value(key, item) for item in value]
    return value


def snapshot_payload(context: ReviewerContext) -> dict[str, Any]:
    """脱敏后的完整快照结构（不含时间戳/随机 UUID，只有业务身份字段）。"""
    payload = context.as_dict()
    return _redact_value("", payload)


def canonical_json(payload: dict[str, Any]) -> str:
    """稳定序列化：键序排序、紧凑分隔符、UTF-8 原文。"""
    return json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
