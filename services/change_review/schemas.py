"""所有审查 Agent 共用的输出契约。

模型只能输出这个形状；服务端再做确定性的位置与证据验证，绝不把模型意见
直接当成已确认漏洞。
"""
from __future__ import annotations

import hashlib
import re
from typing import Any

from pydantic import BaseModel, Field

CATEGORIES = {
    "BUG",
    "SECURITY",
    "PERFORMANCE",
    "ARCHITECTURE",
    "TEST_COVERAGE",
    "MAINTAINABILITY",
}
SEVERITIES = {"CRITICAL", "HIGH", "MEDIUM", "LOW", "INFO"}
VERIFICATIONS = {
    "UNVERIFIED",
    "EVIDENCE_VALID",
    "EVIDENCE_INVALID",
    "CONFIRMED",
    "REJECTED",
}
ROLES = {"supervisor", "code", "security", "test", "architecture", "reviewer"}


class Finding(BaseModel):
    category: str = "BUG"
    severity: str = "INFO"
    title: str = Field(default="", max_length=300)
    description: str = Field(default="", max_length=4000)
    file_path: str = Field(default="", max_length=500)
    start_line: int | None = Field(default=None, ge=0, le=1_000_000)
    end_line: int | None = Field(default=None, ge=0, le=1_000_000)
    quote: str = Field(default="", max_length=1000)
    confidence: float = Field(default=0.0, ge=0.0, le=1.0)
    reasoning: str = Field(default="", max_length=4000)
    recommendation: str = Field(default="", max_length=4000)
    verification_status: str = "UNVERIFIED"

    def normalized(self) -> "Finding":
        self.category = self.category.upper()
        self.severity = self.severity.upper() if self.severity.upper() in SEVERITIES else "INFO"
        self.file_path = self.file_path.strip().lstrip("./")
        return self


class RawFinding(Finding):
    """Agent 原始输出；不可被后续验证或裁决覆盖。"""

    agent_id: str | None = None
    source_agent_role: str = ""
    raw_payload: dict[str, Any] = Field(default_factory=dict)


class ValidatedFinding(RawFinding):
    """经过确定性证据验证后的 Finding；证据状态独立于裁决。"""

    evidence: dict[str, Any] = Field(default_factory=dict)
    evidence_status: str = "UNVERIFIED"


class ReviewedFinding(ValidatedFinding):
    """Reviewer / 人工裁决后的视图；只新增裁决，不改写原始快照。"""

    decision: str = ""
    reviewed_severity: str = ""
    decision_reason: str = ""


class VersionConflictError(Exception):
    """并发修改同一 Finding 时抛出，由 API 层转成 409。"""


class AgentResult(BaseModel):
    role: str
    findings: list[Finding] = Field(default_factory=list)
    summary: str = ""
    error: str = ""


SEVERITY_ORDER = {"INFO": 0, "LOW": 1, "MEDIUM": 2, "HIGH": 3, "CRITICAL": 4}


def parse_findings(text: str) -> tuple[list[Finding], str]:
    """从模型输出里提取 findings；解析失败不吞异常，由调用方标记为失败。"""
    raw = text.strip()
    if raw.startswith("```"):
        raw = re.sub(r"^```(?:json)?\s*", "", raw)
        raw = re.sub(r"\s*```$", "", raw)
    start, end = raw.find("{"), raw.rfind("}")
    if start < 0 or end <= start:
        raise ValueError("模型输出不是 JSON 对象")
    import json

    payload = json.loads(raw[start : end + 1])
    items = payload.get("findings")
    if not isinstance(items, list):
        raise ValueError("模型输出缺少 findings 数组")
    findings = [Finding.model_validate(item).normalized() for item in items if isinstance(item, dict)]
    findings = [
        item
        for item in findings
        if item.category in CATEGORIES and (item.title or item.description)
    ]
    summary = str(payload.get("summary") or "")[:2000]
    return findings, summary


def canonical_key(finding: Finding) -> str:
    """位置按 5 行归一，避免同一处问题被不同 Agent 报成多个 Finding。"""
    path = finding.file_path or "(global)"
    line = finding.start_line or 0
    bucket = (line // 5) * 5 if line else 0
    seed = f"{finding.category}|{path}|{bucket}|{finding.title.lower()[:60]}"
    return hashlib.sha1(seed.encode("utf-8")).hexdigest()[:16]
