"""Reviewer 执行异常（B3-03-01）。

非法输出处理矩阵（审计 §6 对应）：
- JSON 无法解析       -> ResponseParseError（记录解析失败）
- Schema 不合法      -> ResponseSchemaError（拒绝持久化建议）
- Finding ID 不存在  -> ResponseReferenceError（拒绝该输出）
- Evidence ID 不存在 -> ResponseReferenceError（标记输出无效）
- Fingerprint 不匹配 -> FingerprintMismatchError（拒绝执行结果）
- 模型超时           -> ReviewerCallError（记录超时及实际用量状态）
- Token 超限         -> ReviewerCallError（finish_reason=length，记录输出限制）
"""
from __future__ import annotations

from typing import Any


class ReviewerError(Exception):
    """Reviewer 执行链的公共基类。

    ``call_record`` 携带已发生的模型调用留痕（可能为 None）：解析失败时
    raw response 与真实 usage 仍须落库审计。
    """

    def __init__(self, message: str, *, call_record: Any = None) -> None:
        super().__init__(message)
        self.call_record = call_record


class ReviewerInputError(ReviewerError):
    """输入非法：快照缺失/空、指纹格式错误、Run 不匹配等。"""


class ReviewerCallError(ReviewerError):
    """模型调用失败：超时、HTTP 错误、输出被 max_tokens 截断。"""


class ResponseParseError(ReviewerError):
    """LLM 响应不是合法 JSON。"""


class ResponseSchemaError(ReviewerError):
    """JSON 合法但不符合 output_schema.json。"""


class ResponseReferenceError(ReviewerError):
    """引用了上下文中不存在的 Finding/Evidence/Conflict Group。"""


class FingerprintMismatchError(ReviewerError):
    """输出声明的 context_fingerprint 与执行输入不一致。"""


class ExecutionConflict(ReviewerError):
    """同一幂等键被不同输入复用，或同一 Decision Run 并发执行。"""
