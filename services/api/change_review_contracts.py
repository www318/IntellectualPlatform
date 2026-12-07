"""Change Review 响应契约（OpenAPI 声明用）。

这些模型只用于 ``responses={...}`` 声明，**不参与运行时序列化**：
FastAPI 的 ``responses`` 参数只写 OpenAPI 文档，不会像 ``response_model``
那样过滤或校验返回值。因此本模块与既有 API 行为完全解耦——路由仍然返回
手写的 camelCase dict，模型只是把同一份形状写进 OpenAPI，供
``openapi-typescript`` 生成前端类型。

为什么不用 ``response_model``：它会过滤模型之外的字段。Change Review 的
响应是历史兼容产物（部分端点同时给出 camelCase 与 snake_case 字段），
过滤会改变既有 API 行为。

形状来源（逐字段核对，非 UI 反推）：
- ``services/api/routers/change_review_sessions.py``
- ``services/api/routers/change_reviews.py``
- ``services/change_review/{service,analysis_batch,conflict_arbiter}.py``
- ``services/change_review/{conflict,conflict_resolution,validator}/persistence.py``
- ``services/change_review/{finding_versions,human_review/service,human_review/repository}.py``
"""
from __future__ import annotations

from typing import Any

from pydantic import BaseModel, Field


class ContractModel(BaseModel):
    """精确形状：生成的 TS 类型不含索引签名，``Omit`` / ``Pick`` 可用。

    这些模型只用于 ``responses={...}`` 声明，不参与运行时序列化，因此不会
    过滤或拒绝任何字段。保持精确（不放开 ``extra``）是为了让
    ``openapi-typescript`` 生成可直接做类型运算的类型，并让「后端删字段」
    能在前端 ``tsc`` 里立刻暴露。建模遗漏的字段同样会由 ``tsc`` 报出。
    """


# --------------------------------------------------------------------------- #
# 会话
# --------------------------------------------------------------------------- #


class SessionRecord(ContractModel):
    """``_session_row``。"""

    id: str
    digestId: str
    rootRunId: str | None
    teamId: str | None
    strategy: str
    status: str
    totalFiles: int
    reviewedFiles: int
    findingCount: int
    costUsd: float
    createdAt: str
    completedAt: str


class CreateSessionResponse(ContractModel):
    """``prepare_review`` / ``run_review`` 的返回（snake_case）。"""

    review_id: str
    root_run_id: str
    status: str
    summary: dict[str, Any]
    reused: bool | None = None


class StartSessionResponse(ContractModel):
    review_id: str
    root_run_id: str
    status: str
    started: bool
    reused: bool


class AgentRecord(ContractModel):
    """``session_agents``。

    该端点把数据库行原样展开（除 ``cost_usd`` / ``id``），因此同时存在
    snake_case 原始列与 camelCase 补充字段；``completed_at`` 是未格式化的原值。
    """

    id: str
    role: str
    status: str
    runId: str | None
    costUsd: float
    completedAt: str
    findings_count: int | None
    prompt_tokens: int | None
    completion_tokens: int | None
    latency_ms: int | None
    error: str | None
    skip_reason: str | None
    agent_version_id: str | None
    harness_id: str | None
    completed_at: str | None


class FindingRecord(ContractModel):
    """``session_findings``。"""

    id: str
    canonicalFindingId: str | None
    sourceAgentId: str | None
    sourceAgentRole: str | None
    category: str
    severity: str
    title: str
    description: str
    filePath: str | None
    startLine: int | None
    endLine: int | None
    quote: str | None
    confidence: float
    verificationStatus: str
    reasoning: str | None
    recommendation: str | None
    status: str
    version: int
    reviewerDecision: str
    evidence: dict[str, Any]
    rawPayload: dict[str, Any]
    createdAt: str
    updatedAt: str


class FindingSnapshotRecord(ContractModel):
    """``finding_snapshot``（Finding 版本快照）。"""

    id: str
    version: int
    snapshot: dict[str, Any]
    reason: str | None
    createdBy: str | None
    createdAt: str


class AmendFindingResponse(ContractModel):
    findingId: str
    version: int
    snapshot: dict[str, Any]


class FeedbackResponse(ContractModel):
    id: str
    findingId: str
    decision: str


# --------------------------------------------------------------------------- #
# Decision / Decision Run / Evidence / Reviewer
# --------------------------------------------------------------------------- #


class DecisionRecord(ContractModel):
    """``_decision_record``。"""

    id: str
    decisionRunId: str
    findingId: str
    verdict: str
    severity: str | None
    confidence: float | None
    stage: str
    reviewerExecutionId: str | None
    canonicalFindingId: str | None
    reasoningSummary: str
    sequence: int
    createdAt: str


class DecisionRunRecord(ContractModel):
    """``_decision_run_row``。"""

    id: str
    sessionId: str
    status: str
    totalFindings: int
    confirmedCount: int
    rejectedCount: int
    needsHumanCount: int
    decisionCount: int
    startedAt: str
    completedAt: str
    createdAt: str


class DecisionFinding(ContractModel):
    id: str
    category: str
    severity: str
    title: str
    description: str
    filePath: str | None
    startLine: int | None
    endLine: int | None
    quote: str | None
    verificationStatus: str


class DecisionEvidence(ContractModel):
    id: str
    filePath: str | None
    startLine: int | None
    endLine: int | None
    quote: str | None
    type: str
    validationStatus: str
    excerptHash: str | None


class ReviewerExecution(ContractModel):
    id: str
    status: str
    provider: str
    model: str
    promptVersion: str
    contextFingerprint: str | None = None
    promptTokens: int
    completionTokens: int
    latencyMs: int
    costUsd: float
    error: str
    createdAt: str | None = None


class HumanDecisionRecord(ContractModel):
    """``change_review_human_decisions`` 行（Decision 维度）。"""

    id: str
    sequence: int
    actorUserId: str
    action: str
    previousDecision: str | None
    newDecision: str | None
    reason: str
    verdict: str | None
    assignmentId: str | None
    resolutionId: str | None
    createdAt: str


class ValidationCheck(ContractModel):
    checkCode: str
    status: str
    evidenceRef: str
    failureCode: str
    details: str


class ValidationRun(ContractModel):
    """``_run_from_row`` + ``checks``。"""

    id: str
    sessionId: str
    decisionRunId: str
    decisionId: str
    requestHash: str
    inputFingerprint: str
    status: str
    result: str | None
    validatorVersion: str
    error: str
    startedAt: str
    completedAt: str
    createdAt: str
    checks: list[ValidationCheck]


class ConflictResolutionMember(ContractModel):
    """``change_review_conflict_resolution_members`` 行。

    ``suggested_verdict`` / ``suggested_severity`` 一定下发（可为 null），
    因此是「必填但可空」，不是可选字段。
    """

    findingId: str
    suggestedVerdict: str | None
    suggestedSeverity: str | None
    reason: str


class ConflictResolutionRecord(ContractModel):
    """``_resolution_from_row`` + ``members``。"""

    id: str
    sessionId: str
    decisionRunId: str
    conflictGroupId: str
    conflictType: str
    resolution: str
    status: str
    canonicalFindingId: str | None
    rationale: str
    evidenceSnapshot: list[Any]
    resolverVersion: str
    requestHash: str
    createdAt: str
    members: list[ConflictResolutionMember]


class DecisionHistoryEntry(ContractModel):
    kind: str
    sourceId: str
    sequence: int
    createdBy: str | None
    createdAt: str
    stage: str | None
    status: str | None


class DecisionDetailResponse(ContractModel):
    """``decision_detail``。"""

    decision: DecisionRecord
    finding: DecisionFinding
    evidence: list[DecisionEvidence]
    reviewerExecution: ReviewerExecution | None
    conflictResolutions: list[ConflictResolutionRecord]
    humanDecisions: list[HumanDecisionRecord]
    validationHistory: list[ValidationRun]
    sourceDecisionId: str | None
    history: list[DecisionHistoryEntry]


class ValidateDecisionResponse(ContractModel):
    decisionId: str
    validationRunId: str | None
    status: str | None
    result: str | None
    reused: bool
    validatedDecisionId: str | None
    checks: list[Any]
    error: str


class ValidateDecisionRunResponse(ContractModel):
    sessionId: str
    decisionRunId: str
    counts: dict[str, Any]
    total: int
    results: list[Any]


class DecisionValidationHistoryResponse(ContractModel):
    decisionId: str
    items: list[ValidationRun]


class AnalysisBatchCreated(ContractModel):
    """``create_analysis_batch``。"""

    decisionRunId: str
    sessionId: str
    status: str
    created: bool
    contextFingerprint: str
    inputFingerprint: str
    configurationHash: str
    promptVersion: str
    findings: int
    conflicts: int
    omittedFindings: int
    estimatedTokens: int
    budgetLimitTokens: int


class ProposedDecision(ContractModel):
    """``reviewer_persistence.get_proposed_decisions`` 元素。"""

    id: str
    findingId: str
    verdict: str
    confidence: float | None
    rationale: str
    sequence: int


class AnalysisBatchExecuted(ContractModel):
    """``execute_analysis_batch``（``**result`` 由 Reviewer 执行层给出）。"""

    decisionRunId: str
    sessionId: str
    status: str | None
    reused: bool | None = None
    recovered: bool | None = None
    executionId: str | None = None
    decisionIds: list[str] | None = None
    error: str | None = None
    autoValidation: dict[str, Any] | None = None
    decisions: list[ProposedDecision]


class ConflictResolutionRun(ContractModel):
    """``resolve_batch_conflicts``（``**result`` 由 resolver 给出）。"""

    decisionRunId: str
    sessionId: str
    resolutions: list[Any]
    needsHuman: int | None
    reused: int | None
    autoValidation: dict[str, Any] | None = None


# --------------------------------------------------------------------------- #
# 冲突
# --------------------------------------------------------------------------- #


class ConflictMemberRef(ContractModel):
    findingId: str
    role: str


class ConflictGroupRecord(ContractModel):
    """``conflict.persistence.load_groups``。"""

    id: str
    conflictType: str
    canonicalFindingId: str | None
    status: str
    resolution: str | None
    resolutionReason: str | None
    version: int
    createdAt: str
    members: list[ConflictMemberRef]


class ConflictMemberDecision(ContractModel):
    id: str
    decisionRunId: str
    sequence: int
    verdict: str
    severity: str | None
    confidence: float | None
    stage: str
    reviewerExecutionId: str | None
    createdAt: str


class ConflictMemberDetail(ContractModel):
    findingId: str
    role: str
    finding: DecisionFinding | None
    decisions: list[ConflictMemberDecision]
    evidence: list[DecisionEvidence]


class ConflictResolutionDetail(ContractModel):
    """``session_conflict_detail`` 内的裁决行（不含 requestHash / sessionId）。"""

    id: str
    decisionRunId: str
    conflictType: str
    resolution: str
    status: str
    canonicalFindingId: str | None
    rationale: str
    resolverVersion: str
    createdAt: str
    evidenceSnapshot: list[Any]
    members: list[ConflictResolutionMember]


class ConflictArbitration(ContractModel):
    """``_arbitration_row``；``arbitrate`` 额外带 ``reused`` / ``group``。"""

    id: str
    sessionId: str
    conflictGroupId: str
    action: str
    status: str
    canonicalFindingId: str | None
    rationale: str
    previousVersion: int
    newVersion: int
    actorUserId: str
    requestId: str | None
    requestHash: str
    createdAt: str
    reused: bool | None = None
    group: dict[str, Any] | None = None


class ConflictDetailResponse(ContractModel):
    """``session_conflict_detail``。"""

    id: str
    sessionId: str
    conflictType: str
    status: str
    canonicalFindingId: str | None
    resolution: str
    resolutionReason: str
    version: int
    createdAt: str
    resolvedAt: str | None
    memberCount: int
    members: list[ConflictMemberDetail]
    resolutions: list[ConflictResolutionDetail]
    resolutionHistory: list[ConflictResolutionDetail]
    arbitrations: list[ConflictArbitration]


# --------------------------------------------------------------------------- #
# 人工审核（Human Review）
# --------------------------------------------------------------------------- #


class ReviewAssignment(ContractModel):
    """``human_review.repository.assignment_row``。"""

    id: str
    sessionId: str
    decisionId: str
    status: str
    assignedUserId: str | None
    version: int
    createdBy: str
    createdAt: str
    updatedAt: str


class AssignmentHumanDecision(ContractModel):
    """``human_decision_row``（Assignment 维度）。"""

    id: str
    decisionId: str
    assignmentId: str | None
    resolutionId: str | None
    actorUserId: str
    verdict: str
    reason: str
    sequence: int
    createdAt: str


class ReviewHistoryEntry(ContractModel):
    id: str
    humanDecisionId: str
    previousVersion: int | None
    newVersion: int
    previousVerdict: str | None
    newVerdict: str
    changedBy: str
    changeReason: str
    changedAt: str


class ReviewAuditEntry(ContractModel):
    id: str
    actorUserId: str
    action: str
    previousStatus: str | None
    newStatus: str | None
    version: int | None
    requestId: str | None
    detail: dict[str, Any]
    createdAt: str


class ReviewQueueItem(ContractModel):
    """``list_assignments`` 的列表项（Assignment + 决策摘要 + Finding 标题）。"""

    id: str
    sessionId: str
    decisionId: str
    status: str
    assignedUserId: str | None
    version: int
    createdBy: str
    createdAt: str
    updatedAt: str
    decisionVerdict: str | None
    decisionStage: str | None
    findingTitle: str | None
    latestHumanDecision: AssignmentHumanDecision | None


class ReviewQueueResponse(ContractModel):
    sessionId: str
    items: list[ReviewQueueItem]
    limit: int
    offset: int


class ReviewDetailDecision(ContractModel):
    id: str
    decisionRunId: str
    findingId: str
    verdict: str
    severity: str | None
    confidence: float | None
    stage: str
    sequence: int
    reasoningSummary: str
    createdAt: str


class ReviewDetailConflictResolution(ContractModel):
    id: str
    conflictType: str
    resolution: str
    status: str
    rationale: str


class ReviewDetailResponse(ContractModel):
    """``human_review.service.detail``。"""

    assignment: ReviewAssignment
    decision: ReviewDetailDecision
    finding: DecisionFinding | None
    evidence: list[DecisionEvidence]
    reviewerExecution: ReviewerExecution | None
    conflictResolutions: list[ReviewDetailConflictResolution]
    humanDecisions: list[AssignmentHumanDecision]
    history: list[ReviewHistoryEntry]
    audit: list[ReviewAuditEntry]
    validationHistory: list[ValidationRun]
    canSubmit: bool


class ValidationOutcome(ContractModel):
    """人工 ACCEPT 之后由正式 Validator 给出；不等于人工结论。"""

    status: str
    result: str | None
    validationRunId: str | None
    validatedDecisionId: str | None
    reused: bool | None
    reason: str | None
    error: str | None


class SubmitVerdictResponse(ContractModel):
    """``human_review.service.submit_verdict``。"""

    assignment: ReviewAssignment
    humanDecision: AssignmentHumanDecision
    history: list[ReviewHistoryEntry]
    validation: ValidationOutcome | None
    replayed: bool


class ReviewHistoryResponse(ContractModel):
    """``human_review.service.history``。"""

    assignment: ReviewAssignment
    humanDecisions: list[AssignmentHumanDecision]
    history: list[ReviewHistoryEntry]
    audit: list[ReviewAuditEntry]


class QueueAssignment(ContractModel):
    """队列里可直接提交的审核任务摘要（``human_review.service.queue``）。"""

    id: str
    status: str
    version: int
    assignedUserId: str | None
    canSubmit: bool


class HumanReviewQueueItem(ContractModel):
    """人工审核队列条目：Decision + 可选审核任务 + 已成立裁决。"""

    decisionId: str
    sequence: int
    verdict: str
    severity: str | None
    confidence: float | None
    stage: str
    findingId: str
    findingTitle: str
    filePath: str | None
    startLine: int | None
    endLine: int | None
    createdAt: str
    humanDecisions: list[HumanDecisionRecord]
    assignment: QueueAssignment | None
    canSubmit: bool
    canCreateAssignment: bool


class HumanReviewQueue(ContractModel):
    sessionId: str
    canSubmit: bool
    canCreateAssignment: bool
    items: list[HumanReviewQueueItem]


class ConflictHumanReviewMember(ContractModel):
    """冲突复核包的成员建议（``load_resolution_members`` + decisionId）。"""

    id: str
    findingId: str
    suggestedVerdict: str | None
    suggestedSeverity: str | None
    reason: str
    decisionId: str


class ConflictHumanReviewPacket(ContractModel):
    """``conflict_resolution.human_review.human_review_packet``。"""

    id: str
    sessionId: str
    decisionRunId: str
    conflictGroupId: str
    conflictType: str
    resolution: str
    status: str
    canonicalFindingId: str | None
    rationale: str
    evidenceSnapshot: list[Any]
    resolverVersion: str
    requestHash: str
    createdAt: str
    members: list[ConflictHumanReviewMember]
    decisionHistories: list[Any]


class ConflictHumanReviewQueueItem(ContractModel):
    resolutionId: str
    decisionRunId: str
    conflictGroupId: str
    conflictType: str
    rationale: str


class ConflictHumanReviewQueue(ContractModel):
    sessionId: str
    items: list[ConflictHumanReviewQueueItem]


class ConflictHumanDecisionResponse(ContractModel):
    """``conflict_resolution.human_review.apply_human_review`` + 自动验证。"""

    humanDecisionId: str
    decisionId: str
    resolutionId: str
    decisionRunId: str
    action: str
    previousDecision: str
    newDecision: str
    reason: str
    createdAt: str
    autoValidation: dict[str, Any] | None = None


class DeliveryGateBlocker(ContractModel):
    code: str
    waivable: bool
    count: int
    items: list[str]
    detail: str


class DeliveryAuthorizationRecord(ContractModel):
    """``delivery.repository.authorization_row``。"""

    id: str
    sessionId: str
    digestId: str
    decisionRunId: str | None
    action: str
    gateFingerprint: str
    waivedBlockers: list[str]
    reason: str
    actorUserId: str
    requestId: str | None
    requestHash: str
    createdAt: str


class DeliveryGateView(ContractModel):
    """``delivery.service.gate_view``：门禁 + 当前授权 + 可执行动作。"""

    sessionId: str
    digestId: str
    decisionRunId: str | None
    ready: bool
    fingerprint: str
    summary: dict[str, Any]
    blockers: list[DeliveryGateBlocker]
    evaluatedAt: str
    agentStatuses: list[dict[str, Any]]
    openAssignmentCount: int
    authorization: DeliveryAuthorizationRecord | None
    deliveryGranted: bool
    canAuthorize: bool
    allowedActions: list[str]


class DeliveryAuthorizationResponse(ContractModel):
    authorization: DeliveryAuthorizationRecord
    gate: dict[str, Any]
    reused: bool


class DeliveryAuthorizationHistory(ContractModel):
    sessionId: str
    gateFingerprint: str
    deliveryGranted: bool
    current: DeliveryAuthorizationRecord | None
    items: list[DeliveryAuthorizationRecord]


class DeliveryApplyPlanFile(ContractModel):
    """``delivery.apply._plan_file``：单个文件的计划行。"""

    path: str
    changeKind: str
    state: str
    conflictCode: str | None
    reason: str
    beforeSha256: str
    afterSha256: str
    hunks: int
    additions: int
    deletions: int


class DeliveryApplyPlan(ContractModel):
    """``delivery.apply.build_plan``：只读计划（设备未写入任何文件）。"""

    sessionId: str
    digestId: str
    worktreeId: str
    deviceId: str
    worktreeStatus: str
    planHash: str
    ready: bool
    summary: dict[str, Any]
    errors: list[dict[str, Any]]
    files: list[DeliveryApplyPlanFile]
    evaluatedAt: str


class DeliveryApplyRecord(ContractModel):
    """``delivery.repository.apply_row``：追加式 Apply 记录。"""

    id: str
    sessionId: str
    digestId: str
    authorizationId: str
    gateFingerprint: str
    worktreeId: str
    deviceId: str
    planHash: str
    status: str
    fileCount: int
    appliedCount: int
    alreadyAppliedCount: int
    failedCount: int
    error: str
    actorUserId: str
    requestId: str | None
    requestHash: str
    createdAt: str
    completedAt: str | None
    plan: dict[str, Any]


class DeliveryApplyFileResult(ContractModel):
    """``delivery.repository.apply_file_row``：逐文件结果。"""

    path: str
    changeKind: str
    status: str
    beforeSha256: str
    afterSha256: str
    backup: str
    error: str


class DeliveryApplyRequest(ContractModel):
    """``delivery.apply.execute``：计划确认 + 授权校验。"""

    authorizationId: str
    worktreeId: str
    planHash: str


class DeliveryApplyResponse(ContractModel):
    apply: DeliveryApplyRecord
    files: list[DeliveryApplyFileResult]
    reused: bool


class DeliveryApplyHistory(ContractModel):
    sessionId: str
    items: list[DeliveryApplyRecord]


class DeliveryCommitRecord(ContractModel):
    """``delivery.commit``：追加式 Worktree Commit 记录。"""

    id: str
    sessionId: str
    digestId: str
    applyId: str
    authorizationId: str
    gateFingerprint: str
    worktreeId: str
    deviceId: str
    branch: str
    parentHead: str
    commitHash: str
    message: str
    fileCount: int
    status: str
    actorUserId: str
    requestId: str | None
    requestHash: str
    createdAt: str


class DeliveryCommitRequest(ContractModel):
    applyId: str
    message: str


class DeliveryCommitResponse(ContractModel):
    commit: DeliveryCommitRecord
    reused: bool


class DeliveryCiCheck(ContractModel):
    path: str
    expectedSha256: str
    actualSha256: str
    ok: bool
    error: str


class DeliveryCiRecord(ContractModel):
    """``delivery.run_ci``：本地受控校验记录（merge 门禁）。"""

    id: str
    sessionId: str
    commitId: str
    worktreeId: str
    deviceId: str
    result: str
    checks: list[DeliveryCiCheck]
    error: str
    actorUserId: str
    requestId: str | None
    requestHash: str
    createdAt: str


class DeliveryCiRequest(ContractModel):
    commitId: str


class DeliveryCiResponse(ContractModel):
    ci: DeliveryCiRecord
    reused: bool


class DeliveryMergeRecord(ContractModel):
    """``delivery.execute_merge``：追加式 Merge 记录。"""

    id: str
    sessionId: str
    commitId: str
    ciRunId: str
    worktreeId: str
    deviceId: str
    targetBranch: str
    branch: str
    mergedCommit: str
    headAfter: str
    message: str
    status: str
    actorUserId: str
    requestId: str | None
    requestHash: str
    createdAt: str


class DeliveryMergeRequest(ContractModel):
    commitId: str
    targetBranch: str
    message: str


class DeliveryMergeResponse(ContractModel):
    merge: DeliveryMergeRecord
    reused: bool


class DeliveryCommitHistory(ContractModel):
    sessionId: str
    items: list[dict[str, Any]]


class DeliveryAuditStep(ContractModel):
    """交付时间线的一个节点（授权 / Apply / Commit / CI / Merge / 恢复 / 清理）。"""

    stage: str
    at: str
    status: str
    record: dict[str, Any]


class DeliveryConsistencyCheck(ContractModel):
    """服务端记录之间的一致性校验（用于发现断链，而不是只看单步成功）。"""

    code: str
    ok: bool
    detail: str


class DeliveryRecoverableAction(ContractModel):
    action: str
    reason: str
    applyId: str | None = None
    commitId: str | None = None
    worktreeId: str | None = None


class DeliveryAudit(ContractModel):
    """``delivery.recovery.audit``：完整交付审计视图。"""

    sessionId: str
    digestId: str
    gate: dict[str, Any]
    worktree: dict[str, Any] | None
    counts: dict[str, int]
    steps: list[DeliveryAuditStep]
    consistency: list[DeliveryConsistencyCheck]
    consistent: bool
    recoverable: list[DeliveryRecoverableAction]


class DeliveryRecoveryPlan(ContractModel):
    sessionId: str
    consistent: bool
    worktree: dict[str, Any] | None
    actions: list[DeliveryRecoverableAction]


class DeliveryRecoveryRecord(ContractModel):
    """``delivery.repository.recovery_row``：追加式恢复记录。"""

    id: str
    sessionId: str
    worktreeId: str
    deviceId: str
    kind: str
    applyId: str
    status: str
    files: list[dict[str, Any]]
    error: str
    actorUserId: str
    requestId: str | None
    requestHash: str
    createdAt: str


class DeliveryRecoveryRequest(ContractModel):
    """``delivery.recovery`` 的统一恢复入口。

    - ``ROLLBACK_APPLY``：撤销尚未 commit 的 Apply（需要 applyId）
    - ``RESTORE_FILE``：还原单个文件（需要 applyId + path）
    - ``RETRY_CI``：重跑同一 commit 的校验（需要 commitId）
    """

    action: str
    applyId: str | None = None
    commitId: str | None = None
    path: str | None = None


class DeliveryRecoveryResponse(ContractModel):
    action: str
    recovery: DeliveryRecoveryRecord | None = None
    ci: DeliveryCiRecord | None = None
    reused: bool


class DeliveryCleanupRecord(ContractModel):
    """``delivery.repository.cleanup_row``：追加式清理记录。"""

    id: str
    sessionId: str
    worktreeId: str
    deviceId: str
    branch: str
    pathRemoved: bool
    branchRemoved: bool
    branchError: str
    status: str
    error: str
    actorUserId: str
    requestId: str | None
    requestHash: str
    createdAt: str


class DeliveryCleanupRequest(ContractModel):
    worktreeId: str


class DeliveryCleanupResponse(ContractModel):
    cleanup: DeliveryCleanupRecord
    reused: bool


# --------------------------------------------------------------------------- #
# 报告 / 成本 / 汇总 / Diff
# --------------------------------------------------------------------------- #


class SessionCostsAgent(ContractModel):
    role: str
    status: str
    promptTokens: int
    completionTokens: int
    costUsd: float


class SessionCosts(ContractModel):
    sessionId: str
    totalUsd: float
    agents: list[SessionCostsAgent]


class SessionReport(ContractModel):
    """``build_report``（agent / finding 行是原始数据库列）。"""

    id: str
    digestId: str
    rootRunId: str | None
    status: str
    strategy: str
    totalFiles: int
    reviewedFiles: int
    findingCount: int
    costUsd: float
    summary: dict[str, Any]
    agents: list[dict[str, Any]]
    findings: list[dict[str, Any]]


class ReviewReportSession(ContractModel):
    id: str
    digestId: str
    rootRunId: str | None
    strategy: str
    status: str
    totalFiles: int
    reviewedFiles: int
    findingCount: int
    costUsd: float
    summary: dict[str, Any]
    createdAt: str
    completedAt: str


class ReviewReportAgent(ContractModel):
    id: str
    role: str
    status: str
    findingsCount: int
    filesCount: int
    promptTokens: int
    completionTokens: int
    latencyMs: int
    costUsd: float
    error: str
    skipReason: str
    modelProfileId: str
    completedAt: str


class ReviewReportFinding(ContractModel):
    id: str
    canonicalFindingId: str | None
    sourceAgentRole: str | None
    category: str
    severity: str
    title: str
    description: str
    filePath: str | None
    startLine: int | None
    endLine: int | None
    quote: str | None
    confidence: float
    verificationStatus: str
    status: str
    version: int
    createdAt: str


class ReviewReportDecisionRun(ContractModel):
    id: str
    status: str
    totalFindings: int
    confirmedCount: int
    rejectedCount: int
    needsHumanCount: int
    contextFingerprint: str | None
    startedAt: str
    completedAt: str
    createdAt: str


class ReviewReportDecision(ContractModel):
    id: str
    decisionRunId: str
    findingId: str
    verdict: str
    severity: str | None
    confidence: float | None
    stage: str
    reasoningSummary: str
    sequence: int
    createdAt: str


class ReviewReportEvidence(DecisionEvidence):
    decisionId: str


class ReviewReportConflictArbitration(ContractModel):
    id: str
    action: str
    status: str
    canonicalFindingId: str | None
    rationale: str
    previousVersion: int
    newVersion: int
    actorUserId: str
    createdAt: str


class ReviewReportConflict(ContractModel):
    id: str
    conflictType: str
    status: str
    canonicalFindingId: str | None
    resolution: str | None
    resolutionReason: str | None
    version: int
    createdAt: str
    resolvedAt: str | None
    members: list[ConflictMemberRef]
    arbitrations: list[ReviewReportConflictArbitration]


class ReviewReportAssignment(ContractModel):
    id: str
    decisionId: str
    status: str
    assignedUserId: str | None
    version: int
    createdBy: str
    createdAt: str
    updatedAt: str


class ReviewReportHumanDecision(ContractModel):
    id: str
    decisionId: str
    assignmentId: str | None
    actorUserId: str
    action: str
    verdict: str | None
    previousDecision: str | None
    newDecision: str | None
    reason: str
    sequence: int
    createdAt: str


class ReviewReportValidation(ContractModel):
    id: str
    decisionId: str
    decisionRunId: str
    status: str
    result: str | None
    validatorVersion: str
    error: str
    createdAt: str


class ReviewReportReviewerExecution(ContractModel):
    id: str
    decisionRunId: str
    status: str
    provider: str
    model: str
    promptVersion: str
    promptTokens: int
    completionTokens: int
    latencyMs: int
    costUsd: float
    error: str
    createdAt: str


class ReviewReportCost(ContractModel):
    sessionUsd: float
    agentsUsd: float
    reviewerExecutionsUsd: float
    promptTokens: int
    completionTokens: int


class ReviewReportTimelineEntry(ContractModel):
    sequence: int
    type: str
    createdAt: str
    payload: dict[str, Any]


class ReviewReportUnresolved(ContractModel):
    needsHumanDecisions: list[str]
    openConflicts: list[str]
    openAssignments: list[str]
    invalidEvidenceFindings: list[str]
    failedValidations: list[str]
    failedAgents: list[str]


class ReviewReportHumanReview(ContractModel):
    """``build_review_report`` 的 ``humanReview`` 分区。"""

    assignments: list[ReviewReportAssignment]
    humanDecisions: list[ReviewReportHumanDecision]


class ReviewReport(ContractModel):
    """``build_review_report``。"""

    session: ReviewReportSession
    digest: DigestRecord | None
    agents: list[ReviewReportAgent]
    findings: list[ReviewReportFinding]
    decisionRuns: list[ReviewReportDecisionRun]
    decisions: list[ReviewReportDecision]
    evidence: list[ReviewReportEvidence]
    conflicts: list[ReviewReportConflict]
    humanReview: ReviewReportHumanReview
    validations: list[ReviewReportValidation]
    reviewerExecutions: list[ReviewReportReviewerExecution]
    cost: ReviewReportCost
    timeline: list[ReviewReportTimelineEntry]
    unresolved: ReviewReportUnresolved


class DigestDecisions(ContractModel):
    total: int
    proposed: int
    validated: int


class ChangeReviewDigest(ContractModel):
    """``change_review_digest``（租户级只读汇总）。"""

    sessions: int
    runningSessions: int
    decisions: DigestDecisions
    findings: int
    conflicts: int
    humanDecisions: int
    needsHuman: int
    recentSessions: list[SessionRecord]


class SessionDiffFile(ContractModel):
    path: str
    diff: str


class SessionDiff(ContractModel):
    sessionId: str
    files: list[SessionDiffFile]


# --------------------------------------------------------------------------- #
# Digest / 单批审阅（change_reviews.py）
# --------------------------------------------------------------------------- #


class DigestRecord(ContractModel):
    """``_digest_record``。"""

    id: str
    branch: str
    signature: str
    stats: dict[str, Any]
    fileCount: int
    batchCount: int
    status: str
    createdAt: str
    updatedAt: str


class ReviewRecord(ContractModel):
    """``_review_record``。

    同时给出 camelCase 与 snake_case（``latencyMs`` / ``latency_ms``、
    ``createdAt`` / ``created_at``），供桌面端直接复用历史记录。
    """

    id: str
    digestId: str
    batchIndex: int
    sequence: int
    model: str
    status: str
    error: str
    latencyMs: int
    latency_ms: int
    promptTokens: int
    completionTokens: int
    estimatedCostUsd: float
    retryOf: str | None
    createdAt: str
    created_at: str
    groups: list[Any]
    ungrouped: list[Any]
    totals: dict[str, Any]
    result: dict[str, Any] | None


class DigestDetailResponse(ContractModel):
    """``get_digest``：digest 记录 + 快照 + 批次审阅 + 覆盖率。"""

    id: str
    branch: str
    signature: str
    stats: dict[str, Any]
    fileCount: int
    batchCount: int
    status: str
    createdAt: str
    updatedAt: str
    digest: dict[str, Any]
    reviews: list[ReviewRecord]
    coverage: dict[str, Any]


class DeleteDigestResponse(ContractModel):
    deleted: bool


class CoverageFileRow(ContractModel):
    path: str
    status: str
    complete: bool
    batches: list[int]
    requiredBatches: list[int]
    additions: int
    deletions: int


class CoverageBatchRow(ContractModel):
    batchIndex: int
    title: str
    files: list[str]


class DigestCoverage(ContractModel):
    """``build_coverage``。"""

    totalFiles: int
    coveredFiles: int
    missingFiles: int
    percent: float
    completeFiles: int
    completePercent: float
    totalBatches: int
    completedBatches: int
    batchPercent: float
    missingBatches: list[int]
    files: list[CoverageFileRow]
    batches: list[CoverageBatchRow]


class SessionEventFrame(ContractModel):
    """``GET .../sessions/{sid}/events`` 的 SSE ``data:`` 负载。

    服务端 ``event:`` 是 event_type，``data:`` 是本模型的 JSON。
    """

    sequence: int
    type: str
    payload: dict[str, Any]
    createdAt: str


class DigestEventFrame(ContractModel):
    """``GET .../digests/{did}/events`` 的 SSE ``data:`` 负载。

    ``event: review`` 时是 ``ReviewRecord``；``event: done`` / ``timeout`` 时是本模型。
    """

    digestId: str
    completedBatches: int
    after: int | None = None


DigestRecord.model_rebuild()
ReviewReport.model_rebuild()
