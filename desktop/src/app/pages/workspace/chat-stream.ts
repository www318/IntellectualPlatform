import type { ChatProcessStep, ChatUsage, Citation, ToolApproval } from "../../../types";
import type {
  ContextAttachmentPayload,
  ContextBill,
  ContextBillSection,
  ContextItemReceipt,
  ContextSnapshotSummary,
} from "@ipx/ui-contract";
import { reduceAgentEvent, usageFromEvent } from "./process";

/** 一次运行的模型调用授权和逐用途用量（GET /api/runs/{run_id}/model-calls）。 */
export interface RunModelCallRequest {
  id: string;
  authorization_id: string;
  request_key: string;
  purpose: string;
  model: string;
  status: "authorized" | "completed" | "failed" | "unknown" | "denied";
  reason?: string;
  created_at?: string;
  finished_at?: string | null;
}

export interface RunModelCallAuthorization {
  id: string;
  run_id: string;
  conversation_id?: string | null;
  max_requests: number;
  used_requests: number;
  remaining_requests: number;
  allowed_purposes: string[];
  allow_fallback: boolean;
  status: string;
  expires_at?: string;
  created_at?: string;
  updated_at?: string;
  requests: RunModelCallRequest[];
}

export interface RunModelUsageRow {
  purpose: string;
  model: string;
  records: number;
  prompt_tokens: number;
  completion_tokens: number;
  cached_input_tokens?: number;
  reasoning_tokens?: number;
  latency_ms: number;
  cost_usd: number | null;
  unknown_cost: boolean;
}

export interface RunModelCallsView {
  run_id: string;
  authorizations: RunModelCallAuthorization[];
  usage: RunModelUsageRow[];
}

/** 发送时附带的文件上下文；重新生成时原样重放。 */
export interface ChatFileContext {
  path: string;
  content: string;
  truncated: boolean;
}

/** 一轮对话。assistant 轮的正文是流式累加的，结束时才定格。 */
export interface ChatTurn {
  id: string;
  role: "user" | "assistant";
  text: string;
  streaming?: boolean;
  error?: string;
  cancelled?: boolean;
  runId?: string;
  conversationId?: string;
  citations?: Citation[];
  /** assistant：执行过程时间线。 */
  process?: ChatProcessStep[];
  /** assistant：本轮 token 用量。 */
  usage?: ChatUsage;
  /** assistant：本轮模型调用授权、请求账本与逐用途用量。 */
  modelCalls?: RunModelCallsView;
  /** assistant：模型标签，来自 run 事件或选择器。 */
  modelLabel?: string;
  /** assistant：Agent 标签。 */
  agentLabel?: string;
  /** assistant：本轮实际使用的权限模式（来自发送时的选择）。 */
  permission?: "default" | "auto" | "read_only";
  /** assistant：本轮实际加载的技能快照。 */
  skills?: { id: string; name: string; version: number; truncated?: boolean }[];
  /** assistant：本轮以追问结束，等待用户补充。 */
  pendingAnswer?: boolean;
  /** assistant：本轮停在工具审批门槛。 */
  waitingApproval?: boolean;
  approvalId?: string;
  approval?: ToolApproval;
  approvalError?: string;
  /** assistant：待回答的追问 id 与选项。 */
  questionId?: string;
  questionOptions?: string[];
  /** assistant：追问已被回答。 */
  answered?: boolean;
  /** 消息创建时间与完成耗时。 */
  createdAt?: number;
  durationMs?: number;
  /** 流已中断，正在从运行记录同步真实结果；不是正常生成中。 */
  syncing?: boolean;
  /** user：原始问题，重新生成时重放。 */
  prompt?: string;
  /** user：附件内容上下文。 */
  contexts?: ChatFileContext[];
  /** user：附带的当前文件（仅用于展示文件名）。 */
  attachments?: string[];
  /** user：本轮结构化附件快照，重新生成时原样重放。 */
  contextAttachments?: ContextAttachmentPayload[];
  /** user：冻结时就被判定放不下的材料，允许在消息旁解释。 */
  contextOmitted?: ContextItemReceipt[];
  /** assistant：服务端上下文账单（coverage 标明统计范围）。 */
  contextBill?: ContextBill;
  /** assistant：服务端逐项回执，含被省略与被阻止的材料。 */
  contextReceipts?: ContextItemReceipt[];
  /** assistant：最近一次调用快照摘要（每次真实模型调用一份）。 */
  contextSnapshots?: ContextSnapshotSummary[];
}

/** SSE `data` 里的运行事件。字段与 `/agent/{...}/stream` 的实现一一对应。 */
export interface ChatStreamEvent {
  type: string;
  run_id?: string;
  approval_id?: string | null;
  conversation_id?: string;
  agent_id?: string;
  step_id?: string;
  tool?: string;
  agent_name?: string;
  status?: string;
  steps?: { step_id: string; tool: string; agent_name?: string; description?: string }[];
  duration_ms?: number;
  /** 工具结果的已脱敏摘要（step_finished）。 */
  result_summary?: string;
  /** 运行事件记录的重试次数。 */
  attempts?: number;
  error?: string;
  detail?: string;
  text?: string;
  answer?: string;
  citations?: Citation[];
  question?: string;
  question_id?: string;
  options?: string[];
  summary?: string;
  model?: string;
  enabled?: boolean;
  skills?: { id: string; name: string; version: number; truncated?: boolean; content_digest?: string }[];
  reasons?: { code: string; message: string }[];
  prompt_tokens?: number;
  completion_tokens?: number;
  /** context.bill：统计范围、估算方法与分区明细。 */
  coverage?: string;
  estimate_method?: string;
  tokens?: number;
  budget_tokens?: number;
  truncated?: boolean;
  sections?: {
    section?: string;
    items?: number;
    chars?: number;
    tokens?: number;
    budget_tokens?: number;
    dropped?: number;
    truncated?: boolean;
    reasons?: string[];
  }[];
  /** context.snapshot：调用级快照摘要（一次模型调用一条）。 */
  snapshot_id?: string;
  phase?: string;
  attempt?: number;
  estimated_input_tokens?: number;
  included_count?: number;
  omitted_count?: number;
  /** context.bill：用户附件的逐项回执。 */
  attachments?: {
    id?: string;
    kind?: string;
    label?: string;
    status?: string;
    reason_code?: string;
    estimated_tokens?: number;
    content_hash?: string;
  }[];
}

/**
 * 把一条流式事件折叠进 assistant 轮。
 *
 * `delta` 是增量、`answer` 是整段定稿，两者可能都来（先流式后定稿），
 * 所以 `answer` 直接覆盖而不是再拼一次，否则正文会重复一倍。
 */
export function applyEvent(turn: ChatTurn, event: ChatStreamEvent): ChatTurn {
  const runId = event.run_id ? { runId: event.run_id } : {};
  const conversationId = event.conversation_id ? { conversationId: event.conversation_id } : {};
  // Once a turn has settled, stale planner/step events from a slow or duplicated
  // stream must never reopen its process state. WAITING states stay mutable.
  const settled =
    turn.streaming !== true &&
    turn.syncing !== true &&
    !turn.pendingAnswer &&
    !turn.waitingApproval;
  switch (event.type) {
    case "run":
      return {
        ...turn,
        ...runId,
        ...conversationId,
        ...(event.model ? { modelLabel: event.model } : {}),
      };
    case "planner":
    case "plan":
    case "replan":
    case "step_started":
    case "step_finished": {
      if (settled) return turn;
      const process = reduceAgentEvent(turn.process, event);
      return process === undefined || process === turn.process ? turn : { ...turn, process };
    }
    case "usage":
      return { ...turn, usage: usageFromEvent(event) ?? turn.usage };
    case "context.bill": {
      const bill = billFromEvent(event);
      if (!bill) return turn;
      return {
        ...turn,
        ...runId,
        contextBill: bill,
        ...(bill.attachments?.length ? { contextReceipts: bill.attachments } : {}),
      };
    }
    case "context.snapshot": {
      const summary = snapshotFromEvent(event);
      if (!summary) return turn;
      const existing = turn.contextSnapshots ?? [];
      // 同一次调用的重连可能重复广播：按 snapshot_id 覆盖而不是追加。
      const next = existing.some((item) => item.snapshotId === summary.snapshotId)
        ? existing.map((item) => (item.snapshotId === summary.snapshotId ? summary : item))
        : [...existing, summary];
      return { ...turn, ...runId, contextSnapshots: next };
    }
    case "skill_selection_resolved":
      return { ...turn, ...(event.skills ? { skills: event.skills } : {}) };
    case "delta":
      return { ...turn, ...runId, text: event.text ? turn.text + event.text : turn.text };
    case "answer":
      return {
        ...turn,
        ...runId,
        text: event.answer || turn.text,
        citations: event.citations ?? turn.citations ?? [],
      };
    case "question": {
      const process = reduceAgentEvent(turn.process, event);
      return {
        ...turn,
        ...runId,
        ...(process && process !== turn.process ? { process } : {}),
        text: event.question || turn.text || "（Agent 想确认一件事）",
        streaming: false,
        pendingAnswer: true,
        questionId: event.question_id,
        questionOptions: event.options ?? [],
      };
    }
    case "done": {
      const status = (event.status ?? "").toLowerCase();
      // 追问后紧跟着 done(waiting_input) 是正常顺序：保留已拿到的 question 字段。
      if (status === "waiting_input") {
        return { ...turn, ...runId, streaming: false, pendingAnswer: true };
      }
      const base: ChatTurn = {
        ...turn,
        ...runId,
        streaming: false,
        pendingAnswer: false,
        questionId: undefined,
        questionOptions: undefined,
      };
      if (status === "waiting_approval") {
        return {
          ...base,
          waitingApproval: true,
          approvalId: event.approval_id ?? turn.approvalId,
          text: turn.text || "该操作需要审批，通过后运行会自动继续。",
        };
      }
      if (status === "cancelled") {
        return { ...base, cancelled: true, text: turn.text || "运行已取消" };
      }
      if (status === "failed") {
        return { ...base, error: event.detail || event.summary || turn.error || "运行失败" };
      }
      return { ...base, text: turn.text || "（没有返回答案）" };
    }
    case "error":
      return {
        ...turn,
        ...runId,
        streaming: false,
        pendingAnswer: false,
        questionId: undefined,
        questionOptions: undefined,
        error: event.detail || "运行失败",
      };
    default:
      return turn;
  }
}

/**
 * 把 `context.bill` 事件规范成账单对象。
 *
 * 旧服务端没有 `coverage`，按 legacy 处理：它只覆盖 bundle 分区，
 * 不能当成整次模型输入用量展示。
 */
export function billFromEvent(event: {
  type?: string;
  model?: string;
  tokens?: number;
  budget_tokens?: number;
  truncated?: boolean;
  coverage?: string;
  estimate_method?: string;
  sections?: ChatStreamEvent["sections"];
  attachments?: ChatStreamEvent["attachments"];
}): ContextBill | null {
  if (event.type !== "context.bill") return null;
  const sections: ContextBillSection[] = (event.sections ?? [])
    .filter((section) => Boolean(section?.section))
    .map((section) => ({
      section: String(section.section),
      items: Number(section.items ?? 0),
      ...(typeof section.chars === "number" ? { chars: section.chars } : {}),
      tokens: Number(section.tokens ?? 0),
      budgetTokens: Number(section.budget_tokens ?? 0),
      dropped: Number(section.dropped ?? 0),
      truncated: Boolean(section.truncated),
      reasons: Array.isArray(section.reasons) ? section.reasons.map(String) : [],
    }));
  const receipts: ContextItemReceipt[] = (event.attachments ?? [])
    .filter((item) => Boolean(item?.id))
    .map((item) => ({
      id: String(item.id),
      // 服务端只回执用户附件，种类落在附件枚举里；未知种类按 file 展示。
      kind: (["file", "selection", "git_diff", "terminal"].includes(String(item.kind))
        ? String(item.kind)
        : "file") as ContextItemReceipt["kind"],
      label: String(item.label ?? ""),
      status: (["included", "partial", "omitted", "blocked"].includes(String(item.status))
        ? String(item.status)
        : "included") as ContextItemReceipt["status"],
      ...(item.reason_code ? { reasonCode: String(item.reason_code) } : {}),
      ...(typeof item.estimated_tokens === "number"
        ? { estimatedTokens: item.estimated_tokens }
        : {}),
      ...(item.content_hash ? { contentHash: String(item.content_hash) } : {}),
    }));
  const coverage = event.coverage === "model_request"
    ? "model_request"
    : event.coverage === "bundle_only"
      ? "bundle_only"
      : "legacy";
  return {
    ...(event.model ? { model: event.model } : {}),
    tokens: Number(event.tokens ?? 0),
    budgetTokens: Number(event.budget_tokens ?? 0),
    truncated: Boolean(event.truncated),
    sections,
    coverage,
    ...(event.estimate_method ? { estimateMethod: event.estimate_method } : {}),
    ...(receipts.length ? { attachments: receipts } : {}),
  };
}

/**
 * 把 `context.snapshot` 事件规范成调用快照摘要。
 *
 * `coverage` 固定为 model_request：它统计的是一次真实请求的输入估算，
 * 但仍不是提供商返回的计费用量，计费用量只在 `providerUsage` 里。
 */
export function snapshotFromEvent(event: {
  type?: string;
  snapshot_id?: string;
  phase?: string;
  attempt?: number;
  coverage?: string;
  estimate_method?: string;
  estimated_input_tokens?: number;
  budget_tokens?: number;
  included_count?: number;
  omitted_count?: number;
  truncated?: boolean;
  error?: string;
  model?: string;
}): ContextSnapshotSummary | null {
  if (event.type !== "context.snapshot") return null;
  if (!event.snapshot_id) return null;
  return {
    snapshotId: String(event.snapshot_id),
    phase: String(event.phase ?? "answer"),
    attempt: Number(event.attempt ?? 1),
    model: String(event.model ?? ""),
    coverage: String(event.coverage ?? "model_request"),
    estimateMethod: String(event.estimate_method ?? ""),
    estimatedInputTokens: Number(event.estimated_input_tokens ?? 0),
    budgetTokens: Number(event.budget_tokens ?? 0),
    contextWindow: 0,
    maxOutputTokens: 0,
    truncated: Boolean(event.truncated),
    includedCount: Number(event.included_count ?? 0),
    omittedCount: Number(event.omitted_count ?? 0),
  };
}
