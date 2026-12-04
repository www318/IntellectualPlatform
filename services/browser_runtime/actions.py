"""浏览器动作的风险分类。

风险不能只按工具名判断：点击普通标签页和提交付款表单完全不同。这里给出
动作级分类，供工具层在执行前做二次拦截；工具绑定层仍按整个工具审批。
"""
from __future__ import annotations

SENSITIVE_FIELD_TOKENS = ("password", "passwd", "token", "secret", "card", "cvv", "account")
DESTRUCTIVE_TYPES = frozenset({"submit", "purchase", "pay", "send", "delete", "upload"})


def classify_action(action: dict) -> str:
    """返回 LOW / MEDIUM / HIGH / CRITICAL。"""
    kind = str(action.get("type") or action.get("action") or "").strip().lower()
    if kind in DESTRUCTIVE_TYPES:
        return "CRITICAL"
    if kind == "fill":
        field = str(action.get("selector") or action.get("field") or "").lower()
        if any(token in field for token in SENSITIVE_FIELD_TOKENS):
            return "CRITICAL"
        return "HIGH"
    if kind in {"click", "press", "scroll", "select"}:
        return "HIGH"
    if kind in {"screenshot", "read", "extract", "title"}:
        return "LOW"
    return "HIGH"
