"""Reviewer LLM 输入/输出领域模型（B3-03-01）。

分层原则：
- ``ReviewerInput``  —— 只承载**已冻结**的上下文快照，不持 DB 连接、
  不重新执行 build_reviewer_context()；重试必须复用同一快照，
  保证 Decision Run 可重现；
- ``ReviewerOutput`` —— 模型**裁决建议**（Proposed Decision），
  不是最终裁决；最终裁决经 B3-05 验证后才进 VALIDATED 层。
- 所有引用走 ID（finding_id / evidence_id / conflict_group_id），
  由确定性程序核验，模型不得自造文件路径、行号或证据 ID。
"""
from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field
from typing import Any

#: 输出结构版本；变更需递增并同步 output_schema.json。
REVIEWER_OUTPUT_SCHEMA_VERSION = "reviewer-output-v1"

#: Prompt 版本标识；每次 Prompt 修改递增，Decision Run 记录实际使用版本。
REVIEWER_PROMPT_VERSION = "reviewer-prompt-v1"

#: verdict 只允许沿用 B3-01 的 DecisionType 枚举，不扩展。
VERDICTS = ("CONFIRMED", "REJECTED", "DUPLICATE", "NEEDS_HUMAN", "INSUFFICIENT_EVIDENCE")


def evidence_ref_id(finding_id: str, index: int) -> str:
    """证据引用 ID：确定性合成，Prompt 标注与解析校验共用。

    快照证据没有原生 UUID；用 ``{finding_id}#e{index}`` 保证
    同一快照重复构建得到同一 ID，可被确定性程序核验。
    """
    return f"{finding_id}#e{index}"


@dataclass(frozen=True)
class ReviewerInput:
    """一次 Reviewer LLM 执行的完整输入。

    ``context_snapshot`` 必须来自 ``change_review_decision_runs.context_snapshot``
    的已持久化快照（``decode_stored_snapshot``），禁止重新构建。
    """

    decision_run_id: str
    session_id: str
    context_fingerprint: str
    context_snapshot: dict[str, Any]
    reviewer_agent_version_id: str | None = None
    model_profile_id: str = ""
    prompt_version: str = REVIEWER_PROMPT_VERSION

    def request_hash(self) -> str:
        """执行幂等键：同一组输入重试复用原执行记录，不同输入拒绝。

        覆盖 tenant 外的全部执行身份（tenant 由存储层隔离）：
        context_fingerprint + reviewer_agent_version_id + model_profile_id
        + prompt_version + decision_run_id + session_id。
        """
        payload = json.dumps(
            {
                "decisionRunId": self.decision_run_id,
                "sessionId": self.session_id,
                "contextFingerprint": self.context_fingerprint,
                "reviewerAgentVersionId": self.reviewer_agent_version_id or "",
                "modelProfileId": self.model_profile_id,
                "promptVersion": self.prompt_version,
            },
            sort_keys=True,
            separators=(",", ":"),
            ensure_ascii=False,
        )
        return hashlib.sha256(payload.encode("utf-8")).hexdigest()

    def finding_ids(self) -> set[str]:
        return {
            str(item.get("findingId") or "")
            for item in self.context_snapshot.get("findings") or []
            if isinstance(item, dict)
        }

    def evidence_ids(self) -> set[str]:
        ids: set[str] = set()
        for item in self.context_snapshot.get("findings") or []:
            if not isinstance(item, dict):
                continue
            finding_id = str(item.get("findingId") or "")
            for index, _ in enumerate(item.get("evidence") or []):
                ids.add(evidence_ref_id(finding_id, index))
        return ids

    def conflict_group_ids(self) -> set[str]:
        return {
            str(item.get("conflictGroupId") or "")
            for item in self.context_snapshot.get("conflicts") or []
            if isinstance(item, dict)
        }


@dataclass
class ReviewerFindingDecision:
    """模型对单个 Finding 的裁决建议（Proposed，非最终）。"""

    finding_id: str = ""
    verdict: str = "NEEDS_HUMAN"
    confidence: float = 0.0
    rationale: str = ""
    evidence_ids: list[str] = field(default_factory=list)
    conflict_group_ids: list[str] = field(default_factory=list)
    missing_evidence: list[str] = field(default_factory=list)

    def as_dict(self) -> dict[str, Any]:
        return {
            "findingId": self.finding_id,
            "verdict": self.verdict,
            "confidence": self.confidence,
            "rationale": self.rationale,
            "evidenceIds": list(self.evidence_ids),
            "conflictGroupIds": list(self.conflict_group_ids),
            "missingEvidence": list(self.missing_evidence),
        }


@dataclass
class ReviewerOutput:
    """结构化的模型审查输出；仅是建议，等待 B3-05 验证。"""

    schema_version: str = REVIEWER_OUTPUT_SCHEMA_VERSION
    context_fingerprint: str = ""
    overall_assessment: str = ""
    decisions: list[ReviewerFindingDecision] = field(default_factory=list)
    unresolved_questions: list[str] = field(default_factory=list)
    summary: str = ""

    def as_dict(self) -> dict[str, Any]:
        return {
            "schemaVersion": self.schema_version,
            "contextFingerprint": self.context_fingerprint,
            "overallAssessment": self.overall_assessment,
            "decisions": [item.as_dict() for item in self.decisions],
            "unresolvedQuestions": list(self.unresolved_questions),
            "summary": self.summary,
        }


@dataclass(frozen=True)
class ReviewerCallRecord:
    """一次模型调用的真实用量与响应留痕（审计/成本归因用）。"""

    provider: str = ""
    model: str = ""
    raw_response: str = ""
    prompt_tokens: int = 0
    completion_tokens: int = 0
    cached_input_tokens: int = 0
    reasoning_tokens: int = 0
    cache_write_tokens: int = 0
    latency_ms: int = 0
    finish_reason: str = ""
