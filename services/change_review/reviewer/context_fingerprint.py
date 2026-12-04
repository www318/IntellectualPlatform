"""上下文内容指纹：规范化 JSON 的 SHA-256。

指纹只覆盖业务内容（Finding/冲突/证据/摘录/预算结果），排除时间戳与随机
UUID——同一份内容重复构建必须得到同一指纹；内容变化则指纹变化，对应
「快照不可变、变更走新 Run」的持久化约定。
"""
from __future__ import annotations

import hashlib

from services.change_review.reviewer.context_serializer import canonical_json, snapshot_payload
from services.change_review.reviewer.models import ReviewerContext


def context_fingerprint(context: ReviewerContext) -> str:
    return fingerprint_payload(snapshot_payload(context))


def fingerprint_payload(payload: dict) -> str:
    return hashlib.sha256(canonical_json(payload).encode("utf-8")).hexdigest()
