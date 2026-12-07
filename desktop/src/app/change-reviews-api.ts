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
import type { Schemas } from "./api-types";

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

/* ------------------------------------------------------------------ *
 * 响应模型：全部来自后端 OpenAPI 契约，不再手写。
 *
 * `npm run api:types` 从 contracts/openapi/ipx-api-v1.json 生成
 * contracts/openapi/ipx-api.d.ts；后端改字段后这里跟着变，`tsc` 会报出
 * 不兼容的调用点。UI 侧的窄类型（DecisionStage 等）在生成类型上收窄。
 * ------------------------------------------------------------------ */

/** 把生成类型里某个 string 字段收窄成 UI 词表。 */
type Narrow<T, K extends keyof T, V extends string> = Omit<T, K> & { [P in K]: V };

export type ChangeReviewSession = Schemas["SessionRecord"];
export type ChangeReviewAgent = Schemas["AgentRecord"];
export type ChangeReviewFinding = Schemas["FindingRecord"];
export type ConflictResolutionMember = Schemas["ConflictResolutionMember"];
export type ConflictResolution = Schemas["ConflictResolutionRecord"];
export type ConflictMember = Schemas["ConflictMemberRef"];
export type ConflictGroup = Schemas["ConflictGroupRecord"];
export type SessionCosts = Schemas["SessionCosts"];
export type DecisionRecord = Narrow<Schemas["DecisionRecord"], "stage", DecisionStage>;
export type DecisionFinding = Schemas["DecisionFinding"];
export type DecisionEvidence = Schemas["DecisionEvidence"];
export type ReviewerExecution = Schemas["ReviewerExecution"];
export type HumanDecision = Schemas["HumanDecisionRecord"];
export type ValidationCheck = Schemas["ValidationCheck"];
export type ValidationRun = Schemas["ValidationRun"];
export type DecisionHistoryEntry = Schemas["DecisionHistoryEntry"];
export type DecisionDetailResponse = Omit<Schemas["DecisionDetailResponse"], "decision"> & {
  decision: DecisionRecord;
};
export type DecisionRunSummary = Schemas["DecisionRunRecord"];
export type ChangeReviewDigest = Schemas["ChangeReviewDigest"];
export type HumanReviewItem = Schemas["HumanReviewQueueItem"];
export type HumanReviewQueue = Schemas["HumanReviewQueue"];
export type SessionDiff = Schemas["SessionDiff"];
export type DigestRecord = Schemas["DigestRecord"];
export type CreateSessionResponse = Schemas["CreateSessionResponse"];
export type StartSessionResponse = Schemas["StartSessionResponse"];
export type AnalysisBatchCreated = Schemas["AnalysisBatchCreated"];
export type AnalysisBatchExecuted = Schemas["AnalysisBatchExecuted"];
export type ConflictResolutionRun = Schemas["ConflictResolutionRun"];
export type ReviewReport = Schemas["ReviewReport"];
export type SessionEventFrame = Schemas["SessionEventFrame"];

/** 人工审核任务状态机，与 DecisionStage 完全独立。 */
export type AssignmentStatus =
  | "PENDING"
  | "IN_REVIEW"
  | "APPROVED"
  | "REJECTED"
  | "NEEDS_CHANGES"
  | "WITHDRAWN";

export type HumanVerdict = "ACCEPT" | "REJECT" | "REQUEST_REVISION";

export type ReviewAssignment = Schemas["ReviewAssignment"];
export type ReviewAssignmentListItem = Schemas["ReviewQueueItem"];
export type ReviewHistoryEntry = Schemas["ReviewHistoryEntry"];
export type ReviewAuditEntry = Schemas["ReviewAuditEntry"];
export type ValidationOutcome = Schemas["ValidationOutcome"];
export type ReviewQueueResponse = Schemas["ReviewQueueResponse"];
export type ReviewDetailResponse = Schemas["ReviewDetailResponse"];
export type SubmitVerdictResponse = Schemas["SubmitVerdictResponse"];
export type ConflictMemberDetail = Schemas["ConflictMemberDetail"];
export type ConflictResolutionDetail = Schemas["ConflictResolutionDetail"];
export type ConflictDetailResponse = Schemas["ConflictDetailResponse"];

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

export type ConflictArbitration = Omit<Schemas["ConflictArbitration"], "action"> & {
  action: ConflictArbitrationAction;
};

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

/**
 * 冲突组状态：服务端使用 open / resolved / escalated。
 * 未知值原样返回，不伪装成已知状态。
 */
export function conflictStatusLabel(status: string): string {
  if (!status) return "—";
  switch (status.toLowerCase()) {
    case "open":
      return "未终结";
    case "resolved":
      return "已终结";
    case "escalated":
      return "已升级";
    default:
      return status;
  }
}

/**
 * 裁决结果同时可能来自确定性 Resolver（duplicate_merged 等）与人工动作
 * （KEEP_MEMBER 等）；两套词表都要有中文，空值表示尚未裁决。
 */
export function resolutionLabel(value: string): string {
  switch (value) {
    case "":
      return "未裁决";
    case "duplicate_merged":
      return "重复已合并";
    case "severity_adopted":
      return "采用较高严重度";
    case "evidence_arbitrated":
      return "按证据裁决";
    case "needs_human":
      return "需人工裁决";
    default:
      return arbitrationLabel(value);
  }
}

/** 裁决运行状态（RESOLVED / NEEDS_HUMAN）。 */
export function resolutionStatusLabel(status: string): string {
  if (!status) return "—";
  switch (status.toUpperCase()) {
    case "RESOLVED":
      return "已裁决";
    case "NEEDS_HUMAN":
      return "需人工";
    default:
      return status;
  }
}

const ASSIGNMENT_STATUS_LABELS: Record<string, string> = {
  PENDING: "待处理",
  IN_REVIEW: "审核中",
  APPROVED: "已接受",
  REJECTED: "已驳回",
  NEEDS_CHANGES: "需修订",
  WITHDRAWN: "已撤回",
};

/**
 * 人工审核任务状态机文案。它与 DecisionStage 完全独立：APPROVED 只表示
 * 审核结论，不代表 VALIDATED。
 */
export function assignmentStatusLabel(status: string): string {
  if (!status) return "—";
  return ASSIGNMENT_STATUS_LABELS[status] ?? status;
}

/* ------------------------------------------------------------------ *
 * 请求体：UI 侧形状，函数内显式映射到后端线格式（camelCase → snake_case），
 * 因此不直接复用生成类型。
 * ------------------------------------------------------------------ */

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

export interface CreateSessionRequest {
  digestId: string;
  strategy?: string;
  teamId?: string | null;
  options?: Record<string, unknown>;
  /** true 时只冻结输入，客户端随后调用 startSession 并订阅事件流。 */
  deferExecution?: boolean;
}

export interface AnalysisBatchRequest {
  modelProfileId?: string;
  reviewerAgentVersionId?: string | null;
  budgetTokens?: number | null;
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

/* ------------------------------------------------------------------ *
 * 受控交付（Delivery）
 *
 * 契约来自 `services/api/routers/change_review_sessions.py`（gate /
 * authorization / apply / commit / ci / merge / audit / recovery / cleanup）
 * 与 `services/api/change_review_contracts.py`；响应形状直接取生成类型。
 *
 * 前端只负责发起动作与展示服务端记录，不自行判断授权是否有效、不推断
 * 门禁通过、不把本地内容校验描述成 GitHub Actions。
 * ------------------------------------------------------------------ */

export type DeliveryGate = Schemas["DeliveryGateView"];
export type DeliveryGateBlocker = Schemas["DeliveryGateBlocker"];
export type DeliveryAuthorizationRecord = Schemas["DeliveryAuthorizationRecord"];
export type DeliveryAuthorizationHistory = Schemas["DeliveryAuthorizationHistory"];
export type DeliveryApplyPlan = Schemas["DeliveryApplyPlan"];
export type DeliveryApplyPlanFile = Schemas["DeliveryApplyPlanFile"];
export type DeliveryApplyRecord = Schemas["DeliveryApplyRecord"];
export type DeliveryApplyHistory = Schemas["DeliveryApplyHistory"];
export type DeliveryApplyResponse = Schemas["DeliveryApplyResponse"];
export type DeliveryCommitRecord = Schemas["DeliveryCommitRecord"];
export type DeliveryCommitHistory = Schemas["DeliveryCommitHistory"];
export type DeliveryCiRecord = Schemas["DeliveryCiRecord"];
export type DeliveryMergeRecord = Schemas["DeliveryMergeRecord"];
export type DeliveryAudit = Schemas["DeliveryAudit"];
export type DeliveryAuditStep = Schemas["DeliveryAuditStep"];
export type DeliveryRecoveryPlan = Schemas["DeliveryRecoveryPlan"];
export type DeliveryRecoveryResponse = Schemas["DeliveryRecoveryResponse"];
export type DeliveryCleanupResponse = Schemas["DeliveryCleanupResponse"];

/** 授权动作：服务端只接受这三个值。 */
export type DeliveryAuthorizationAction = "APPROVE" | "WAIVE" | "REJECT";

export const DELIVERY_BLOCKER_LABELS: Record<string, string> = {
  SESSION_NOT_FINISHED: "审查未结束",
  NO_DECISIONS: "没有决策",
  HUMAN_REVIEW_OPEN: "人工审核未完成",
  VALIDATION_MISSING: "已确认问题未验证",
  VALIDATION_FAILED: "验证失败",
  VALIDATION_NEEDS_HUMAN: "验证挂起",
  AGENTS_FAILED: "部分 Reviewer 失败",
  NEEDS_HUMAN_DECISIONS: "存在需人工裁决的决策",
  CONFLICTS_OPEN: "冲突未终结",
  CONFLICTS_NEEDS_HUMAN: "冲突等待人工",
  BLOCKING_FINDINGS: "存在阻塞级问题",
};

export function deliveryBlockerLabel(code: string): string {
  return DELIVERY_BLOCKER_LABELS[code] ?? code;
}

/** 交付阶段中文名：只覆盖服务端实际使用的值，未知值原样显示。 */
export function deliveryStageLabel(stage: string): string {
  switch (stage) {
    case "authorization":
      return "授权";
    case "apply":
      return "Apply";
    case "commit":
      return "Commit";
    case "ci":
      return "本地校验";
    case "merge":
      return "Merge";
    case "recovery":
      return "恢复";
    case "cleanup":
      return "清理";
    default:
      return stage || "—";
  }
}

function deliveryPath(sessionId: string, suffix: string): string {
  return `/change-reviews/sessions/${enc(sessionId)}/${suffix}`;
}

export async function getDeliveryGate(sessionId: string): Promise<DeliveryGate> {
  return client.request<DeliveryGate>(deliveryPath(sessionId, "delivery-gate"));
}

export async function listDeliveryAuthorizations(
  sessionId: string,
): Promise<DeliveryAuthorizationHistory> {
  return client.request<DeliveryAuthorizationHistory>(
    deliveryPath(sessionId, "delivery-gate/authorizations"),
  );
}

/** 人工放行 / 豁免 / 拒绝。`expectedFingerprint` 必须是用户确认时的门禁指纹。 */
export async function authorizeDelivery(
  sessionId: string,
  body: {
    action: DeliveryAuthorizationAction;
    reason: string;
    expectedFingerprint: string;
    waivedBlockers?: string[];
  },
): Promise<Schemas["DeliveryAuthorizationResponse"]> {
  return client.request(deliveryPath(sessionId, "delivery-gate/authorizations"), {
    method: "POST",
    body,
  });
}

/** 只读 Apply 计划：不会写入任何文件，返回的 planHash 是执行凭证。 */
export async function buildDeliveryApplyPlan(
  sessionId: string,
  worktreeId: string,
): Promise<DeliveryApplyPlan> {
  return client.request<DeliveryApplyPlan>(deliveryPath(sessionId, "delivery-apply/plan"), {
    method: "POST",
    body: { worktreeId },
  });
}

export async function listDeliveryApplies(sessionId: string): Promise<DeliveryApplyHistory> {
  return client.request<DeliveryApplyHistory>(deliveryPath(sessionId, "delivery-apply"));
}

export async function executeDeliveryApply(
  sessionId: string,
  body: { authorizationId: string; worktreeId: string; planHash: string },
): Promise<DeliveryApplyResponse> {
  return client.request<DeliveryApplyResponse>(deliveryPath(sessionId, "delivery-apply"), {
    method: "POST",
    body,
  });
}

export async function executeDeliveryCommit(
  sessionId: string,
  body: { applyId: string; message: string },
): Promise<Schemas["DeliveryCommitResponse"]> {
  return client.request(deliveryPath(sessionId, "delivery-commit"), {
    method: "POST",
    body,
  });
}

/** 本地受控校验：逐文件比对 HEAD 内容 SHA-256，不是 GitHub Actions。 */
export async function runDeliveryCi(
  sessionId: string,
  commitId: string,
): Promise<Schemas["DeliveryCiResponse"]> {
  return client.request(deliveryPath(sessionId, "delivery-ci"), {
    method: "POST",
    body: { commitId },
  });
}

export async function executeDeliveryMerge(
  sessionId: string,
  body: { commitId: string; targetBranch: string; message: string },
): Promise<Schemas["DeliveryMergeResponse"]> {
  return client.request(deliveryPath(sessionId, "delivery-merge"), {
    method: "POST",
    body,
  });
}

export async function listDeliveryCommits(sessionId: string): Promise<DeliveryCommitHistory> {
  return client.request<DeliveryCommitHistory>(deliveryPath(sessionId, "delivery-commits"));
}

export async function getDeliveryAudit(sessionId: string): Promise<DeliveryAudit> {
  return client.request<DeliveryAudit>(deliveryPath(sessionId, "delivery-audit"));
}

export async function getDeliveryRecoveryPlan(
  sessionId: string,
): Promise<DeliveryRecoveryPlan> {
  return client.request<DeliveryRecoveryPlan>(
    deliveryPath(sessionId, "delivery-recovery-plan"),
  );
}

export async function executeDeliveryRecovery(
  sessionId: string,
  body: { action: "ROLLBACK_APPLY" | "RESTORE_FILE" | "RETRY_CI"; applyId?: string; commitId?: string; path?: string },
): Promise<DeliveryRecoveryResponse> {
  return client.request<DeliveryRecoveryResponse>(deliveryPath(sessionId, "delivery-recover"), {
    method: "POST",
    body,
  });
}

export async function executeDeliveryCleanup(
  sessionId: string,
  worktreeId: string,
): Promise<DeliveryCleanupResponse> {
  return client.request<DeliveryCleanupResponse>(deliveryPath(sessionId, "delivery-cleanup"), {
    method: "POST",
    body: { worktreeId },
  });
}
