/**
 * Change Review API 层：类型 + Service（读 + 已实现的写操作）。
 *
 * 契约来源（以服务端代码为准，不是 UI 反推）：
 * - `services/api/routers/change_review_sessions.py`（会话 / Decision / Human
 *   Review / 冲突 / 事件流；仓库根的 OpenAPI 快照 `contracts/openapi/ipx-api-v1.json`
 *   尚未包含这组端点，以路由源码为准）。
 * - `services/api/routers/change_reviews.py`（Digest 创建与单批审阅）。
 * - `services/change_review/reviewer/models.py`（B3-01）：裁决词表。
 * - `services/change_review/validator/persistence.py`（B3-05）：验证历史形状。
 * - `services/change_review/conflict_resolution/persistence.py`（B3-04）：裁决形状。
 * - `services/change_review/conflict_arbiter.py`（CR-16）：人工冲突裁决。
 *
 * 职责边界：前端只展示与发起用户操作，业务规则与最终状态判断一律以服务端
 * 返回为准。前端不自己改 stage、不判断证据有效性、不决定冲突裁决。
 *
 * 已核实的后端现状（不要再写成「未实现」）：
 * 1. `GET /api/change-reviews/sessions/{sid}/decision-runs` 已存在，Decision
 *    Explorer 可以先选 Run；`decision-runs/{rid}/decisions` 接受显式 rid。
 * 2. Human Review 写入端点已存在：创建任务 / 提交裁决（Idempotency-Key +
 *    expectedVersion）/ 撤回 / 历史。Finding 级 `feedback` 仍只是轻量反馈，
 *    不是人工裁决，两者不可混用。
 * 3. `change_review_decision_evidence` 有生产写入路径：`create_decision` 与
 *    Validator 都会写；只有修复前的历史决策行才是空证据。
 * 4. 验证运行记录挂在**被验证的 PROPOSED 决策**上（`validation_runs.decision_id`
 *    = 源决策 id）。VALIDATED 是验证通过后追加的新行（新 id），所以
 *    `GET .../decisions/{validated_id}` 的 `validationHistory` 恒为空；
 *    接口用 `sourceDecisionId` 指回源行。
 * 5. Session 列表固定返回最近 30 条，无分页 / 筛选参数。
 * 6. 发起审查走「创建 Digest → 创建 Session（可延迟执行）→ 启动」三步，
 *    启动与批次创建都由服务端幂等键保护，重复点击不会产生第二个任务。
 */
import { client } from "./api";

/** 裁决结论（B3-01）：CONFIRMED / REJECTED / DUPLICATE / NEEDS_HUMAN / INSUFFICIENT_EVIDENCE。 */
export type DecisionVerdict =
  | "CONFIRMED"
  | "REJECTED"
  | "DUPLICATE"
  | "NEEDS_HUMAN"
  | "INSUFFICIENT_EVIDENCE";

/** 决策阶段：PROPOSED（模型建议）/ VALIDATED（B3-05 验证通过后追加）。 */
export type DecisionStage = "PROPOSED" | "VALIDATED";

export type DecisionStageFilter = "ALL" | DecisionStage;

export const DECISION_VERDICTS: readonly DecisionVerdict[] = [
  "CONFIRMED",
  "REJECTED",
  "DUPLICATE",
  "NEEDS_HUMAN",
  "INSUFFICIENT_EVIDENCE",
] as const;

export function verdictLabel(verdict: string): string {
  switch (verdict) {
    case "CONFIRMED":
      return "确认";
    case "REJECTED":
      return "驳回";
    case "DUPLICATE":
      return "重复";
    case "NEEDS_HUMAN":
      return "需人工裁决";
    case "INSUFFICIENT_EVIDENCE":
      return "证据不足";
    default:
      return verdict || "未知";
  }
}

export function stageLabel(stage: string): string {
  if (stage === "VALIDATED") return "已验证";
  if (stage === "PROPOSED") return "已提议";
  return stage || "未知";
}

/** 路由只有一个 id 段：用 `:` 连接复合键（UUID 本身不含 `:`）。 */
export function encodeCompositeId(...parts: string[]): string {
  return parts.join(":");
}

export function decodeCompositeId(id: string | null, expected: number): string[] | null {
  if (!id) return null;
  const parts = id.split(":");
  if (parts.length !== expected || parts.some((part) => part === "")) return null;
  return parts;
}

export interface ChangeReviewSession {
  id: string;
  digestId: string;
  rootRunId: string | null;
  teamId: string | null;
  strategy: string;
  status: string;
  totalFiles: number;
  reviewedFiles: number;
  findingCount: number;
  costUsd: number;
  createdAt: string;
  completedAt: string;
}

export interface ChangeReviewAgent {
  id: string;
  role: string;
  status: string;
  findings_count?: number;
  findingsCount?: number;
  prompt_tokens?: number;
  completion_tokens?: number;
  latency_ms?: number;
  costUsd: number;
  error?: string | null;
  skip_reason?: string | null;
  skipReason?: string | null;
  agent_version_id?: string | null;
  harness_id?: string | null;
  runId: string | null;
  completedAt: string;
}

export interface ChangeReviewFinding {
  id: string;
  canonicalFindingId: string | null;
  sourceAgentId: string | null;
  sourceAgentRole: string | null;
  category: string;
  severity: string;
  title: string;
  description: string;
  filePath: string | null;
  startLine: number | null;
  endLine: number | null;
  quote: string | null;
  confidence: number;
  verificationStatus: string;
  reasoning: string | null;
  recommendation: string | null;
  status: string;
  version: number;
  reviewerDecision: string;
  evidence: Record<string, unknown>;
  rawPayload: Record<string, unknown>;
  createdAt: string;
  updatedAt: string;
}

export interface ConflictResolutionMember {
  id: string;
  findingId: string;
  suggestedVerdict: string;
  suggestedSeverity: string;
  reason: string;
}

export interface ConflictResolution {
  id: string;
  sessionId: string;
  decisionRunId: string;
  conflictGroupId: string;
  conflictType: string;
  resolution: string;
  status: string;
  canonicalFindingId: string | null;
  rationale: string;
  evidenceSnapshot: unknown[];
  resolverVersion: string;
  requestHash: string;
  createdAt: string;
  members: ConflictResolutionMember[];
}

export interface ConflictMember {
  findingId: string;
  role: string;
}

/**
 * 冲突分组（`GET .../sessions/{sid}/conflicts`）。
 * 结构以 `services/change_review/conflict/persistence.py::load_groups` 为准。
 */
export interface ConflictGroup {
  id: string;
  conflictType: string;
  canonicalFindingId: string | null;
  status: string;
  resolution: string;
  resolutionReason: string;
  /** 人工裁决用的乐观锁版本；提交裁决时必须带上。 */
  version: number;
  createdAt: string;
  members: ConflictMember[];
}

export interface SessionCosts {
  sessionId: string;
  totalUsd: number;
  agents: Array<{
    role: string;
    status: string;
    promptTokens: number;
    completionTokens: number;
    costUsd: number;
  }>;
}

export interface DecisionRecord {
  id: string;
  decisionRunId: string;
  findingId: string;
  /** 裁决结论，见 DecisionVerdict；服务端字段名是 `decision`，这里映射为 verdict。 */
  verdict: string;
  severity: string;
  confidence: number | null;
  stage: DecisionStage;
  reviewerExecutionId: string | null;
  canonicalFindingId: string | null;
  reasoningSummary: string;
  sequence: number;
  createdAt: string;
}

export interface DecisionFinding {
  id: string;
  category: string;
  severity: string;
  title: string;
  description: string;
  filePath: string | null;
  startLine: number | null;
  endLine: number | null;
  quote: string | null;
  verificationStatus: string;
}

export interface DecisionEvidence {
  id: string;
  filePath: string | null;
  startLine: number | null;
  endLine: number | null;
  quote: string | null;
  type: string;
  validationStatus: string;
  excerptHash: string | null;
}

export interface ReviewerExecution {
  id: string;
  status: string;
  provider: string;
  model: string;
  promptVersion: string;
  contextFingerprint: string;
  promptTokens: number;
  completionTokens: number;
  latencyMs: number;
  costUsd: number;
  error: string;
  createdAt: string;
}

export interface HumanDecision {
  id: string;
  sequence: number;
  actorUserId: string;
  action: string;
  previousDecision: string | null;
  newDecision: string | null;
  reason: string;
  /** ACCEPT / REJECT / REQUEST_REVISION；历史 feedback 行为 null。 */
  verdict?: string | null;
  assignmentId?: string | null;
  createdAt: string;
}

/** 人工审核任务状态机，与 DecisionStage 完全独立。 */
export type AssignmentStatus =
  | "PENDING"
  | "IN_REVIEW"
  | "APPROVED"
  | "REJECTED"
  | "NEEDS_CHANGES"
  | "WITHDRAWN";

export type HumanVerdict = "ACCEPT" | "REJECT" | "REQUEST_REVISION";

export interface ReviewAssignment {
  id: string;
  sessionId: string;
  decisionId: string;
  status: AssignmentStatus;
  assignedUserId: string | null;
  version: number;
  createdBy: string;
  createdAt: string;
  updatedAt: string;
}

export interface ReviewAssignmentListItem extends ReviewAssignment {
  decisionVerdict: string | null;
  decisionStage: DecisionStage | null;
  findingTitle: string;
  latestHumanDecision: HumanDecision | null;
}

export interface ReviewHistoryEntry {
  id: string;
  humanDecisionId: string;
  previousVersion: number | null;
  newVersion: number;
  previousVerdict: string | null;
  newVerdict: string;
  changedBy: string;
  changeReason: string;
  changedAt: string;
}

export interface ReviewAuditEntry {
  id: string;
  actorUserId: string;
  action: string;
  previousStatus: string | null;
  newStatus: string | null;
  version: number | null;
  requestId: string | null;
  detail: Record<string, unknown>;
  createdAt: string;
}

/** 人工 ACCEPT 之后由正式 Validator 给出的结果，不等于人工结论。 */
export interface ValidationOutcome {
  status: "COMPLETED" | "SKIPPED" | "FAILED" | "NOT_TRIGGERED";
  result?: string | null;
  validationRunId?: string | null;
  validatedDecisionId?: string | null;
  reused?: boolean;
  reason?: string;
  error?: string;
}

export interface ReviewQueueResponse {
  sessionId: string;
  items: ReviewAssignmentListItem[];
  limit: number;
  offset: number;
}

export interface ReviewDetailResponse {
  assignment: ReviewAssignment;
  decision: {
    id: string;
    decisionRunId: string;
    findingId: string;
    verdict: string;
    severity: string;
    confidence: number | null;
    stage: DecisionStage;
    sequence: number;
    reasoningSummary: string;
    createdAt: string;
  };
  finding: DecisionFinding | null;
  evidence: DecisionEvidence[];
  reviewerExecution: ReviewerExecution | null;
  conflictResolutions: Array<{
    id: string;
    conflictType: string;
    resolution: string;
    status: string;
    rationale: string;
  }>;
  humanDecisions: HumanDecision[];
  history: ReviewHistoryEntry[];
  audit: ReviewAuditEntry[];
  validationHistory: ValidationRun[];
  canSubmit: boolean;
}

export interface SubmitVerdictResponse {
  assignment: ReviewAssignment;
  humanDecision: HumanDecision;
  history: ReviewHistoryEntry[];
  validation: ValidationOutcome | null;
  replayed: boolean;
}

export interface ConflictMemberDetail {
  findingId: string;
  role: string;
  /** 跨会话 Finding 只返回 ID，不返回内容。 */
  finding: DecisionFinding | null;
  decisions: Array<{
    id: string;
    decisionRunId: string;
    sequence: number;
    verdict: string;
    severity: string;
    confidence: number | null;
    stage: DecisionStage;
    reviewerExecutionId: string | null;
    createdAt: string;
  }>;
  evidence: DecisionEvidence[];
}

export interface ConflictResolutionDetail {
  id: string;
  decisionRunId: string;
  conflictType: string;
  resolution: string;
  status: string;
  canonicalFindingId: string | null;
  rationale: string;
  resolverVersion: string;
  createdAt: string;
  evidenceSnapshot: unknown[];
  members: Array<{
    findingId: string;
    suggestedVerdict: string | null;
    suggestedSeverity: string | null;
    reason: string;
  }>;
}

export interface ConflictArbitration {
  id: string;
  sessionId: string;
  conflictGroupId: string;
  action: ConflictArbitrationAction;
  status: string;
  canonicalFindingId: string | null;
  rationale: string;
  previousVersion: number;
  newVersion: number;
  actorUserId: string;
  requestId: string | null;
  requestHash: string;
  createdAt: string;
  /** 同一请求重放时为 true，表示复用既有裁决行。 */
  reused?: boolean;
}

export type ConflictArbitrationAction =
  | "KEEP_MEMBER"
  | "KEEP_ALL"
  | "REJECT_ALL"
  | "ESCALATE"
  | "REOPEN";

export const CONFLICT_ARBITRATION_ACTIONS: readonly ConflictArbitrationAction[] = [
  "KEEP_MEMBER",
  "KEEP_ALL",
  "REJECT_ALL",
  "ESCALATE",
  "REOPEN",
] as const;

export function arbitrationLabel(action: string): string {
  switch (action) {
    case "KEEP_MEMBER":
      return "保留该成员";
    case "KEEP_ALL":
      return "全部保留";
    case "REJECT_ALL":
      return "全部驳回";
    case "ESCALATE":
      return "升级人工";
    case "REOPEN":
      return "重新打开";
    default:
      return action || "未知";
  }
}

export interface ConflictDetailResponse {
  id: string;
  sessionId: string;
  conflictType: string;
  status: string;
  canonicalFindingId: string | null;
  resolution: string;
  resolutionReason: string;
  /** 提交人工裁决必须携带的当前版本。 */
  version: number;
  createdAt: string;
  resolvedAt: string | null;
  memberCount: number;
  members: ConflictMemberDetail[];
  resolutions: ConflictResolutionDetail[];
  resolutionHistory: ConflictResolutionDetail[];
  /** 人工裁决历史（追加式）。 */
  arbitrations: ConflictArbitration[];
}

export interface ValidationCheck {
  checkCode: string;
  status: string;
  evidenceRef: string;
  failureCode: string;
  details: string;
}

export interface ValidationRun {
  id: string;
  sessionId: string;
  decisionRunId: string;
  decisionId: string;
  requestHash: string;
  inputFingerprint: string;
  status: string;
  result: string;
  validatorVersion: string;
  error: string;
  startedAt: string;
  completedAt: string;
  createdAt: string;
  checks: ValidationCheck[];
}

export interface DecisionHistoryEntry {
  kind: "DECISION" | "HUMAN_DECISION" | "VALIDATION";
  sourceId: string;
  sequence: number;
  createdBy: string | null;
  createdAt: string;
  stage?: string;
  status?: string;
}

export interface DecisionDetailResponse {
  decision: DecisionRecord;
  finding: DecisionFinding;
  /** 来自 `change_review_decision_evidence`；由 `create_decision` 与验证器写入。 */
  evidence: DecisionEvidence[];
  /** 无执行行时为 null；后端不返回 Reviewer 原始响应，前端不得自行构造。 */
  reviewerExecution: ReviewerExecution | null;
  conflictResolutions: ConflictResolution[];
  humanDecisions: HumanDecision[];
  validationHistory: ValidationRun[];
  /**
   * VALIDATED 行的被验证源决策（PROPOSED）。验证运行记录挂在源行上，
   * 因此 VALIDATED 自身的 `validationHistory` 为空，需用此字段回到源决策。
   */
  sourceDecisionId: string | null;
  history: DecisionHistoryEntry[];
}

/** 一次 Reviewer 执行（Decision Run），见 `GET .../decision-runs`。 */
export interface DecisionRunSummary {
  id: string;
  sessionId: string;
  status: string;
  totalFindings: number;
  confirmedCount: number;
  rejectedCount: number;
  needsHumanCount: number;
  decisionCount: number;
  startedAt: string;
  completedAt: string;
  createdAt: string;
}

/** 租户级汇总，全部为 SQL 聚合结果（`GET /change-reviews/digest`）。 */
export interface ChangeReviewDigest {
  sessions: number;
  runningSessions: number;
  decisions: { total: number; proposed: number; validated: number };
  findings: number;
  conflicts: number;
  humanDecisions: number;
  needsHuman: number;
  recentSessions: ChangeReviewSession[];
}

export interface HumanReviewItem {
  decisionId: string;
  sequence: number;
  verdict: string;
  severity: string;
  confidence: number | null;
  stage: DecisionStage;
  findingId: string;
  findingTitle: string;
  filePath: string | null;
  startLine: number | null;
  endLine: number | null;
  createdAt: string;
  humanDecisions: HumanDecision[];
}

export interface HumanReviewQueue {
  sessionId: string;
  /**
   * 旧版只读队列（`/human-decisions`）恒为 false：正式裁决走
   * `/human-reviews` 的 assignment 端点，UI 不得在这里显示提交按钮。
   */
  canSubmit: boolean;
  items: HumanReviewItem[];
}

export interface SessionDiff {
  sessionId: string;
  files: Array<{ path: string; diff: string }>;
}

/** Digest 创建请求：文件内容必须来自本机 Rust 侧脱敏后的采集结果。 */
export interface DigestFileInput {
  path: string;
  status: string;
  additions: number;
  deletions: number;
  diff: string;
}

export interface CreateDigestRequest {
  branch: string;
  signature: string;
  stats: Record<string, number>;
  files: DigestFileInput[];
  batches: Array<{ index: number; files: DigestFileInput[] }>;
}

export interface DigestRecord {
  id: string;
  branch: string;
  signature: string;
  stats: Record<string, number>;
  fileCount: number;
  batchCount: number;
  status: string;
  createdAt: string;
  updatedAt: string;
}

export interface CreateSessionRequest {
  digestId: string;
  strategy?: string;
  teamId?: string | null;
  options?: Record<string, unknown>;
  /** true 时只冻结输入，客户端随后调用 startSession 并订阅事件流。 */
  deferExecution?: boolean;
}

export interface CreateSessionResponse {
  review_id: string;
  root_run_id: string;
  status: string;
  summary: Record<string, unknown>;
  reused?: boolean;
}

export interface StartSessionResponse {
  review_id: string;
  root_run_id: string;
  status: string;
  started: boolean;
  reused: boolean;
}

export interface AnalysisBatchRequest {
  modelProfileId?: string;
  reviewerAgentVersionId?: string | null;
  budgetTokens?: number | null;
}

export interface AnalysisBatchCreated {
  decisionRunId: string;
  sessionId: string;
  status: string;
  created: boolean;
  contextFingerprint: string;
  inputFingerprint: string;
  configurationHash: string;
  promptVersion: string;
  findings: number;
  conflicts: number;
  omittedFindings: number;
  estimatedTokens: number;
  budgetLimitTokens: number;
}

export interface AnalysisBatchExecuted {
  decisionRunId: string;
  sessionId: string;
  status: string;
  reused?: boolean;
  recovered?: boolean;
  executionId?: string;
  decisionIds?: string[];
  error?: string;
  decisions: Array<{
    id: string;
    findingId: string;
    verdict: string;
    confidence: number | null;
    rationale: string;
    sequence: number;
  }>;
}

export interface ConflictResolutionRun {
  decisionRunId: string;
  sessionId: string;
  resolutions: Array<Record<string, unknown>>;
  needsHuman: number;
  reused: number;
}

export interface ReviewReport {
  session: {
    id: string;
    digestId: string;
    rootRunId: string | null;
    strategy: string;
    status: string;
    totalFiles: number;
    reviewedFiles: number;
    findingCount: number;
    costUsd: number;
    summary: Record<string, unknown>;
    createdAt: string;
    completedAt: string;
  };
  digest: {
    id: string;
    branch: string;
    signature: string;
    stats: Record<string, number>;
    fileCount: number;
    batchCount: number;
    status: string;
    createdAt: string;
    updatedAt: string;
  } | null;
  agents: Array<{
    id: string;
    role: string;
    status: string;
    findingsCount: number;
    filesCount: number;
    promptTokens: number;
    completionTokens: number;
    latencyMs: number;
    costUsd: number;
    error: string;
    skipReason: string;
    modelProfileId: string;
    completedAt: string;
  }>;
  findings: Array<{
    id: string;
    canonicalFindingId: string | null;
    sourceAgentRole: string;
    category: string;
    severity: string;
    title: string;
    description: string;
    filePath: string | null;
    startLine: number | null;
    endLine: number | null;
    quote: string | null;
    confidence: number;
    verificationStatus: string;
    status: string;
    version: number;
    createdAt: string;
  }>;
  decisionRuns: Array<{
    id: string;
    status: string;
    totalFindings: number;
    confirmedCount: number;
    rejectedCount: number;
    needsHumanCount: number;
    contextFingerprint: string;
    startedAt: string;
    completedAt: string;
    createdAt: string;
  }>;
  decisions: Array<{
    id: string;
    decisionRunId: string;
    findingId: string;
    verdict: string;
    severity: string | null;
    confidence: number | null;
    stage: DecisionStage;
    reasoningSummary: string;
    sequence: number;
    createdAt: string;
  }>;
  evidence: Array<DecisionEvidence & { decisionId: string }>;
  conflicts: Array<{
    id: string;
    conflictType: string;
    status: string;
    resolution: string;
    resolutionReason: string;
    canonicalFindingId: string | null;
    version: number;
    createdAt: string;
    resolvedAt: string | null;
    members: ConflictMember[];
    arbitrations: Array<{
      id: string;
      action: string;
      status: string;
      canonicalFindingId: string | null;
      rationale: string;
      previousVersion: number;
      newVersion: number;
      actorUserId: string;
      createdAt: string;
    }>;
  }>;
  humanReview: {
    assignments: Array<{
      id: string;
      decisionId: string;
      status: AssignmentStatus;
      assignedUserId: string | null;
      version: number;
      createdBy: string;
      createdAt: string;
      updatedAt: string;
    }>;
    humanDecisions: Array<{
      id: string;
      decisionId: string;
      assignmentId: string | null;
      actorUserId: string;
      action: string;
      verdict: string | null;
      previousDecision: string | null;
      newDecision: string | null;
      reason: string;
      sequence: number;
      createdAt: string;
    }>;
  };
  validations: Array<{
    id: string;
    decisionId: string;
    decisionRunId: string;
    status: string;
    result: string;
    validatorVersion: string;
    error: string;
    createdAt: string;
  }>;
  reviewerExecutions: Array<{
    id: string;
    decisionRunId: string;
    status: string;
    provider: string;
    model: string;
    promptVersion: string;
    promptTokens: number;
    completionTokens: number;
    latencyMs: number;
    costUsd: number;
    error: string;
    createdAt: string;
  }>;
  cost: {
    sessionUsd: number;
    agentsUsd: number;
    reviewerExecutionsUsd: number;
    promptTokens: number;
    completionTokens: number;
  };
  timeline: Array<{
    sequence: number;
    type: string;
    createdAt: string;
    payload: Record<string, unknown>;
  }>;
  unresolved: {
    needsHumanDecisions: string[];
    openConflicts: string[];
    openAssignments: string[];
    invalidEvidenceFindings: string[];
    failedValidations: string[];
    failedAgents: string[];
  };
}

/** SSE 帧：服务端 `event:` 是 event_type，`data` 是完整事件对象。 */
export interface SessionEventFrame {
  sequence: number;
  type: string;
  payload: Record<string, unknown>;
  createdAt: string;
}

function enc(value: string): string {
  return encodeURIComponent(value);
}

export async function listChangeReviewSessions(): Promise<ChangeReviewSession[]> {
  return client.request<ChangeReviewSession[]>("/change-reviews/sessions");
}

export async function getChangeReviewSession(sessionId: string): Promise<ChangeReviewSession> {
  return client.request<ChangeReviewSession>(`/change-reviews/sessions/${enc(sessionId)}`);
}

export async function listChangeReviewAgents(sessionId: string): Promise<ChangeReviewAgent[]> {
  return client.request<ChangeReviewAgent[]>(`/change-reviews/sessions/${enc(sessionId)}/agents`);
}

export async function listChangeReviewFindings(sessionId: string): Promise<ChangeReviewFinding[]> {
  return client.request<ChangeReviewFinding[]>(
    `/change-reviews/sessions/${enc(sessionId)}/findings`,
  );
}

export async function listChangeReviewConflicts(sessionId: string): Promise<ConflictGroup[]> {
  return client.request<ConflictGroup[]>(`/change-reviews/sessions/${enc(sessionId)}/conflicts`);
}

export async function getChangeReviewCosts(sessionId: string): Promise<SessionCosts> {
  return client.request<SessionCosts>(`/change-reviews/sessions/${enc(sessionId)}/costs`);
}

export async function getChangeReviewDigest(): Promise<ChangeReviewDigest> {
  return client.request<ChangeReviewDigest>("/change-reviews/digest");
}

export async function getConflictDetail(
  sessionId: string,
  conflictId: string,
): Promise<ConflictDetailResponse> {
  return client.request<ConflictDetailResponse>(
    `/change-reviews/sessions/${enc(sessionId)}/conflicts/${enc(conflictId)}`,
  );
}

function reviewPath(sessionId: string, assignmentId?: string): string {
  const base = `/change-reviews/sessions/${enc(sessionId)}/human-reviews`;
  return assignmentId ? `${base}/${enc(assignmentId)}` : base;
}

export async function listHumanReviews(
  sessionId: string,
  filters: { status?: string; decisionId?: string; assignedUser?: string; limit?: number; offset?: number } = {},
): Promise<ReviewQueueResponse> {
  const params = new URLSearchParams();
  for (const [key, value] of Object.entries(filters)) {
    if (value !== undefined && value !== "" && value !== null) params.set(key, String(value));
  }
  const query = params.toString();
  return client.request<ReviewQueueResponse>(`${reviewPath(sessionId)}${query ? `?${query}` : ""}`);
}

export async function createHumanReview(
  sessionId: string,
  decisionId: string,
  assignedUserId?: string,
): Promise<ReviewAssignment> {
  return client.request<ReviewAssignment>(reviewPath(sessionId), {
    method: "POST",
    body: { decisionId, assignedUserId: assignedUserId ?? null },
  });
}

export async function getHumanReview(
  sessionId: string,
  assignmentId: string,
): Promise<ReviewDetailResponse> {
  return client.request<ReviewDetailResponse>(reviewPath(sessionId, assignmentId));
}

/**
 * 提交人工裁决。
 *
 * `idempotencyKey` 必须由调用方为一次用户操作生成并复用：网络重试时服务端
 * 返回原结果，不会产生第二条裁决。`expectedVersion` 用于乐观锁。
 */
export async function submitHumanVerdict(
  sessionId: string,
  assignmentId: string,
  body: { verdict: HumanVerdict; reason: string; expectedVersion: number },
  idempotencyKey: string,
): Promise<SubmitVerdictResponse> {
  return client.request<SubmitVerdictResponse>(`${reviewPath(sessionId, assignmentId)}/decisions`, {
    method: "POST",
    body,
    headers: { "Idempotency-Key": idempotencyKey },
  });
}

export async function withdrawHumanReview(
  sessionId: string,
  assignmentId: string,
  body: { expectedVersion: number; reason: string },
): Promise<ReviewAssignment> {
  return client.request<ReviewAssignment>(`${reviewPath(sessionId, assignmentId)}/withdraw`, {
    method: "POST",
    body,
  });
}

export async function getHumanReviewHistory(
  sessionId: string,
  assignmentId: string,
): Promise<{
  assignment: ReviewAssignment;
  humanDecisions: HumanDecision[];
  history: ReviewHistoryEntry[];
  audit: ReviewAuditEntry[];
}> {
  return client.request(`${reviewPath(sessionId, assignmentId)}/history`);
}

export async function getHumanReviewQueue(sessionId: string): Promise<HumanReviewQueue> {
  return client.request<HumanReviewQueue>(
    `/change-reviews/sessions/${enc(sessionId)}/human-decisions`,
  );
}

export async function getSessionDiff(sessionId: string): Promise<SessionDiff> {
  return client.request<SessionDiff>(`/change-reviews/sessions/${enc(sessionId)}/diff`);
}

/** 列出会话内全部 Decision Run（只读），供 Decision Explorer 先选 Run。 */
export async function listDecisionRuns(sessionId: string): Promise<DecisionRunSummary[]> {
  return client.request<DecisionRunSummary[]>(
    `/change-reviews/sessions/${enc(sessionId)}/decision-runs`,
  );
}

export async function listDecisions(
  sessionId: string,
  decisionRunId: string,
): Promise<DecisionRecord[]> {
  return client.request<DecisionRecord[]>(
    `/change-reviews/sessions/${enc(sessionId)}/decision-runs/${enc(decisionRunId)}/decisions`,
  );
}

export async function getDecisionDetail(
  sessionId: string,
  decisionId: string,
): Promise<DecisionDetailResponse> {
  return client.request<DecisionDetailResponse>(
    `/change-reviews/sessions/${enc(sessionId)}/decisions/${enc(decisionId)}`,
  );
}

/** 本地筛选：后端列表接口无筛选参数，筛选只作用于已加载的本 Run 数据。 */
export function filterDecisions(
  decisions: DecisionRecord[],
  stage: DecisionStageFilter,
  query: string,
): DecisionRecord[] {
  const needle = query.trim().toLowerCase();
  return decisions.filter((decision) => {
    if (stage !== "ALL" && decision.stage !== stage) return false;
    if (!needle) return true;
    return (
      decision.id.toLowerCase().includes(needle) ||
      decision.findingId.toLowerCase().includes(needle) ||
      decision.verdict.toLowerCase().includes(needle) ||
      (decision.canonicalFindingId ?? "").toLowerCase().includes(needle)
    );
  });
}

export function countDecisionsByStage(decisions: DecisionRecord[]): {
  total: number;
  proposed: number;
  validated: number;
} {
  return {
    total: decisions.length,
    proposed: decisions.filter((item) => item.stage === "PROPOSED").length,
    validated: decisions.filter((item) => item.stage === "VALIDATED").length,
  };
}

/* ------------------------------------------------------------------ *
 * 发起审查：Digest → Session → 启动 / Analysis Batch
 * ------------------------------------------------------------------ */

export async function createDigest(body: CreateDigestRequest): Promise<DigestRecord> {
  return client.request<DigestRecord>("/change-reviews/digests", {
    method: "POST",
    body,
  });
}

export async function getDigest(digestId: string): Promise<DigestRecord> {
  return client.request<DigestRecord>(`/change-reviews/digests/${enc(digestId)}`);
}

/**
 * 创建审查会话。
 *
 * `idempotencyKey` 必须由调用方为一次用户操作生成并复用：重复点击或网络重试
 * 时服务端复用同一个会话，不会创建第二个审查任务。
 */
export async function createSession(
  body: CreateSessionRequest,
  idempotencyKey: string,
): Promise<CreateSessionResponse> {
  return client.request<CreateSessionResponse>("/change-reviews/sessions", {
    method: "POST",
    body: {
      digest_id: body.digestId,
      strategy: body.strategy ?? "full",
      team_id: body.teamId ?? null,
      options: body.options ?? {},
      deferExecution: body.deferExecution ?? false,
    },
    headers: { "Idempotency-Key": idempotencyKey },
  });
}

/** 启动已 prepared 的会话；重复调用幂等，不会产生第二个批次。 */
export async function startSession(sessionId: string): Promise<StartSessionResponse> {
  return client.request<StartSessionResponse>(
    `/change-reviews/sessions/${enc(sessionId)}/start`,
    { method: "POST" },
  );
}

/** 创建（或复用）一个 Analysis Batch：冻结 Reviewer 输入上下文。 */
export async function createAnalysisBatch(
  sessionId: string,
  body: AnalysisBatchRequest = {},
): Promise<AnalysisBatchCreated> {
  return client.request<AnalysisBatchCreated>(
    `/change-reviews/sessions/${enc(sessionId)}/decision-runs`,
    { method: "POST", body },
  );
}

/** 执行（或恢复）一个 Analysis Batch 的 Reviewer 调用；同键成功执行直接复用。 */
export async function executeAnalysisBatch(
  sessionId: string,
  decisionRunId: string,
  body: AnalysisBatchRequest = {},
): Promise<AnalysisBatchExecuted> {
  return client.request<AnalysisBatchExecuted>(
    `/change-reviews/sessions/${enc(sessionId)}/decision-runs/${enc(decisionRunId)}/execute`,
    { method: "POST", body },
  );
}

/** 对一个 Analysis Batch 的全部冲突组执行确定性裁决（追加式、同输入幂等）。 */
export async function resolveBatchConflicts(
  sessionId: string,
  decisionRunId: string,
): Promise<ConflictResolutionRun> {
  return client.request<ConflictResolutionRun>(
    `/change-reviews/sessions/${enc(sessionId)}/decision-runs/${enc(decisionRunId)}/conflict-resolutions`,
    { method: "POST" },
  );
}

/* ------------------------------------------------------------------ *
 * 冲突人工裁决（CR-16）
 * ------------------------------------------------------------------ */

export async function listConflictArbitrations(
  sessionId: string,
  conflictId: string,
): Promise<ConflictArbitration[]> {
  return client.request<ConflictArbitration[]>(
    `/change-reviews/sessions/${enc(sessionId)}/conflicts/${enc(conflictId)}/arbitrations`,
  );
}

/**
 * 提交人工冲突裁决。
 *
 * `expectedVersion` 是乐观锁：版本过期返回 409 并附带最新冲突组快照。
 * 已终结（resolved）的冲突组必须先 REOPEN 才能再次裁决。
 */
export async function arbitrateConflict(
  sessionId: string,
  conflictId: string,
  body: {
    action: ConflictArbitrationAction;
    rationale: string;
    expectedVersion: number;
    canonicalFindingId?: string | null;
  },
): Promise<ConflictArbitration> {
  return client.request<ConflictArbitration>(
    `/change-reviews/sessions/${enc(sessionId)}/conflicts/${enc(conflictId)}/arbitrations`,
    { method: "POST", body },
  );
}

/* ------------------------------------------------------------------ *
 * 报告与事件流
 * ------------------------------------------------------------------ */

export async function getReviewReport(sessionId: string): Promise<ReviewReport> {
  return client.request<ReviewReport>(
    `/change-reviews/sessions/${enc(sessionId)}/review-report`,
  );
}

/**
 * 订阅会话事件流（SSE）。
 *
 * 服务端按 `run_events.sequence` 断点续传：重连时把 `after` 设为已收到的最大
 * sequence 即可补齐，不会重复投递。调用方负责去重与终止判断。
 */
export function streamSessionEvents(
  sessionId: string,
  options: { after?: number; timeout?: number; signal?: AbortSignal } = {},
): AsyncGenerator<SessionEventFrame, void, void> {
  const params = new URLSearchParams();
  params.set("after", String(options.after ?? 0));
  params.set("timeout", String(options.timeout ?? 30));
  const path = `/change-reviews/sessions/${enc(sessionId)}/events?${params.toString()}`;
  return (async function* () {
    for await (const frame of client.stream(path, { signal: options.signal })) {
      if (frame.event === "timeout") {
        const payload = safeParse(frame.data);
        yield {
          sequence: Number(payload.after ?? options.after ?? 0),
          type: "timeout",
          payload,
          createdAt: "",
        };
        continue;
      }
      const payload = safeParse(frame.data);
      yield {
        sequence: Number(payload.sequence ?? 0),
        type: String(payload.type ?? frame.event ?? ""),
        payload: (payload.payload as Record<string, unknown>) ?? {},
        createdAt: String(payload.createdAt ?? ""),
      };
    }
  })();
}

function safeParse(raw: string): Record<string, unknown> {
  try {
    const parsed = JSON.parse(raw) as unknown;
    return parsed && typeof parsed === "object" ? (parsed as Record<string, unknown>) : {};
  } catch {
    return {};
  }
}

/** 终态事件：收到后不再需要重连。 */
export const TERMINAL_EVENT_TYPES: readonly string[] = [
  "execution.run.succeeded",
  "execution.run.failed",
  "execution.run.cancelled",
  "done",
  "error",
];

export function isTerminalEvent(type: string): boolean {
  return TERMINAL_EVENT_TYPES.includes(type);
}
