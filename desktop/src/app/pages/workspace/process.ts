/**
 * Observable execution process shown inside an Agent answer.
 *
 * The runtime already emits plan/step/question/usage events for every run.
 * This module turns those events (live SSE or persisted run events) into the
 * timeline rendered above the answer: which tools, RAG lookups, MCP servers and
 * sub-agents were involved, plus their status and latency.
 *
 * Only pure logic lives here — React renders the timeline in `ChatPanel`.
 */
import type { ContextBill, ContextItemReceipt, ContextSnapshotSummary } from "@ipx/ui-contract";

import type {
  AgentStreamEvent,
  ChatProcessKind,
  ChatProcessStatus,
  ChatProcessStep,
  ChatUsage,
  RunEventItem,
} from "../../../types";

const TOOL_PRESENTATION: Record<string, { label: string; kind: ChatProcessKind }> = {
  knowledge_search: { label: "检索知识库", kind: "retrieval" },
  compare_versions: { label: "对比文档版本", kind: "retrieval" },
  web_search: { label: "搜索网页", kind: "web" },
  web_fetch: { label: "抓取网页", kind: "web" },
  web_research: { label: "深度网页研究", kind: "web" },
  workspace_read: { label: "读取工作区文件", kind: "workspace" },
  workspace_write: { label: "写入工作区文件", kind: "workspace" },
  workspace_list: { label: "列出工作区文件", kind: "workspace" },
  publish_artifact: { label: "发布交付物", kind: "workspace" },
  ask_user: { label: "询问用户", kind: "agent" },
};

export const PROCESS_BADGES: Record<ChatProcessKind, string> = {
  retrieval: "RAG",
  mcp: "MCP",
  agent: "Agent",
  web: "Web",
  workspace: "文件",
  tool: "工具",
  plan: "规划",
};

function prettyTool(tool: string): string {
  return tool.replace(/_+/g, " ").trim() || "执行步骤";
}

function mcpLabel(tool: string): string {
  const body = tool.replace(/^mcp__?/i, "");
  const parts = body.split("__").filter(Boolean);
  if (parts.length >= 2) return `MCP · ${parts[0]} / ${parts.slice(1).join(" / ")}`;
  return `MCP · ${prettyTool(body)}`;
}

/** Friendly label and category for one tool name. */
export function toolPresentation(tool: string): { label: string; kind: ChatProcessKind } {
  const key = tool.trim().toLowerCase();
  if (!key) return { label: "执行步骤", kind: "tool" };
  const known = TOOL_PRESENTATION[key];
  if (known) return known;
  if (key.startsWith("mcp__") || key.startsWith("mcp_") || key.includes("__mcp")) {
    return { label: mcpLabel(tool), kind: "mcp" };
  }
  if (
    key === "delegate" ||
    key.startsWith("delegate_") ||
    key.startsWith("spawn_") ||
    key.startsWith("agent_") ||
    key.includes("subagent")
  ) {
    return { label: `调用 Agent · ${prettyTool(tool)}`, kind: "agent" };
  }
  return { label: prettyTool(tool), kind: "tool" };
}

function statusOf(raw: string | undefined): ChatProcessStatus {
  switch ((raw ?? "").toLowerCase()) {
    case "completed":
    case "succeeded":
    case "success":
    case "ok":
      return "completed";
    case "failed":
    case "error":
      return "failed";
    case "skipped":
    case "cancelled":
      return "skipped";
    case "waiting_approval":
    case "waiting_input":
      return "waiting";
    default:
      return "running";
  }
}

function makeStep(
  id: string,
  tool: string,
  status: ChatProcessStatus,
  extra: Partial<ChatProcessStep> = {},
): ChatProcessStep {
  const presentation = toolPresentation(tool);
  return {
    id: id || tool || `step-${Math.random().toString(36).slice(2, 8)}`,
    tool,
    label: presentation.label,
    kind: presentation.kind,
    status,
    ...extra,
  };
}

function upsert(
  steps: ChatProcessStep[],
  id: string,
  tool: string,
  patch: Partial<ChatProcessStep>,
): ChatProcessStep[] {
  const next = steps.slice();
  const index = next.findIndex((step) => step.id === id);
  if (index >= 0) {
    const existing = next[index];
    next[index] = {
      ...existing,
      ...patch,
      tool: existing.tool || tool,
      label: patch.label ?? existing.label,
    };
    return next;
  }
  next.push(makeStep(id, tool, patch.status ?? "running", patch));
  return next;
}

/** Map a plan payload onto pending timeline rows without dropping earlier rounds. */
function planEntries(raw: unknown, prefix: string): ChatProcessStep[] {
  if (!Array.isArray(raw)) return [];
  return raw
    .filter((step): step is Record<string, unknown> => typeof step === "object" && step !== null)
    .map((step, index) => {
      const entry = makeStep(
        String(step.step_id ?? `${prefix}-${index}`),
        String(step.tool ?? ""),
        "pending",
      );
      return step.agent_name
        ? {
            ...entry,
            label: `Agent · ${String(step.agent_name)}`,
            kind: "agent" as const,
            detail: entry.tool || undefined,
          }
        : entry;
    });
}

/**
 * 再规划决策：无论继续还是停止都留一行，说明这一轮为什么进入下一步。
 * 决策本身是已完成的判断，不参与“N 步”统计。
 */
function decisionStep(round: number, decision: string, continues: boolean): ChatProcessStep {
  return {
    id: `decision-${round || "latest"}`,
    tool: "",
    label: continues ? "继续规划" : "停止自动执行",
    kind: "plan",
    status: "completed",
    detail: decision || undefined,
  };
}

/** 规划来源：模型规划、规则回退或沿用已保存计划，必须让用户看得见。 */
function plannerExplanation(input: {
  mode?: string;
  reason?: string;
  model?: string;
  error?: string;
  candidates?: string[];
}): { label: string; detail: string } {
  const mode = String(input.mode ?? "rules");
  if (mode === "model") {
    const model = input.model ? ` ${input.model}` : "";
    const candidates = input.candidates?.length ?? 0;
    return {
      label: "模型规划",
      detail: `${model.trim() || "模型"} · 候选工具 ${candidates} 个`,
    };
  }
  if (mode === "checkpoint") {
    return { label: "沿用已保存计划", detail: "恢复运行，不再重新规划已冻结的轮次。" };
  }
  const detail = (() => {
    switch (input.reason) {
      case "model_error":
        return `模型规划失败（${input.error || "未知错误"}），已改用规则规划。`;
      case "empty_plan":
        return "模型没有给出可用步骤，已改用规则规划。";
      case "no_model":
        return "未配置可用的规划模型，使用规则规划。";
      case "planner_disabled":
        return "规划器已关闭，使用规则规划。";
      case "small_talk":
        return "寒暄无需调用工具，直接回答。";
      case "self_inquiry":
        return "询问助手自身，直接回答，不检索资料。";
      case "resumed":
        return "沿用运行中保存的计划。";
      default:
        return input.reason ? `规则规划（${input.reason}）` : "使用规则规划。";
    }
  })();
  return { label: "规则回退", detail };
}

function plannerStep(input: {
  mode?: string;
  reason?: string;
  model?: string;
  error?: string;
  candidates?: string[];
}): ChatProcessStep {
  const { label, detail } = plannerExplanation(input);
  return {
    id: "planner",
    tool: "",
    label,
    kind: "plan",
    status: "completed",
    detail,
  };
}

/** Apply one live SSE event to the running timeline. */
export function reduceAgentEvent(
  steps: ChatProcessStep[] | undefined,
  event: AgentStreamEvent,
): ChatProcessStep[] | undefined {
  const current = steps ?? [];
  if (event.type === "planner") {
    const others = current.filter((step) => step.id !== "planner");
    return [...others, plannerStep(event)];
  }
  if (event.type === "plan") {
    // 规划来源行与再规划决策行不是工具步骤，替换计划时必须保留。
    return [...current.filter((step) => step.kind === "plan"), ...planEntries(event.steps, "plan")];
  }
  if (event.type === "replan") {
    const round = Number(event.iteration ?? 0) || 0;
    const planned = planEntries(event.steps, `round-${round}`);
    const withDecision = [...current, decisionStep(round, event.decision ?? "", planned.length > 0)];
    return planned.reduce(
      (acc, entry) => upsert(acc, entry.id, entry.tool, entry),
      withDecision,
    );
  }
  if (event.type === "step_started" && event.step_id) {
    return upsert(current, event.step_id, event.tool || "", {
      status: "running",
      ...(event.agent_name
        ? {
            label: `Agent · ${event.agent_name}`,
            kind: "agent" as const,
            detail: event.tool || undefined,
          }
        : {}),
    });
  }
  if (event.type === "step_finished" && event.step_id) {
    const summary = event.result_summary?.trim();
    return upsert(current, event.step_id, event.tool || "", {
      status: statusOf(event.status),
      durationMs: event.duration_ms,
      detail: event.error || undefined,
      ...(summary ? { summary } : {}),
      ...(typeof event.attempts === "number" && event.attempts > 0
        ? { attempts: event.attempts }
        : {}),
      ...(event.agent_name ? { label: `Agent · ${event.agent_name}`, kind: "agent" as const } : {}),
    });
  }
  if (event.type === "question" && event.step_id) {
    return upsert(current, event.step_id, event.tool || "ask_user", {
      status: "waiting",
      detail: event.question || undefined,
    });
  }
  // 未命中任何过程事件时保持原引用：调用方据此判断无需重渲染。
  return steps;
}

/**
 * 从持久化步骤事件里取出工具回执。
 *
 * `result_summary` 嵌在 `attributes` 里，且可能被服务端截断；这里只做透传，
 * 不猜测缺失字段。`attempts` 为 0 或缺失时不展示。
 */
function stepReceipt(payload: Record<string, unknown>): Partial<ChatProcessStep> {
  const attributes = (payload.attributes ?? {}) as Record<string, unknown>;
  const rawSummary = attributes.result_summary ?? payload.result_summary;
  const summary = typeof rawSummary === "string" ? rawSummary.trim() : "";
  const attempts = Number(payload.attempts ?? 0);
  return {
    ...(summary ? { summary } : {}),
    ...(Number.isFinite(attempts) && attempts > 0 ? { attempts } : {}),
  };
}

/** Rebuild the timeline from persisted ``run_events`` (non-streaming runs). */
export function processFromRunEvents(events: RunEventItem[]): ChatProcessStep[] {
  let steps: ChatProcessStep[] = [];
  const ordered = [...events].sort((a, b) => a.aggregate_version - b.aggregate_version);
  for (const event of ordered) {
    const payload = event.payload ?? {};
    const id = String(payload.step_id ?? "");
    const tool = String(payload.tool ?? "");
    const detail = payload.error ? String(payload.error) : undefined;
    const receipt = stepReceipt(payload);
    switch (event.event_type) {
      case "execution.planner.selected": {
        steps = [...steps, plannerStep({
          mode: String(payload.mode ?? "rules"),
          reason: String(payload.reason ?? ""),
          model: String(payload.model ?? ""),
          error: String(payload.error ?? ""),
          candidates: Array.isArray(payload.candidates)
            ? payload.candidates.map((name) => String(name))
            : [],
        })];
        break;
      }
      case "execution.plan.created": {
        const attributes = (payload.attributes ?? {}) as Record<string, unknown>;
        const planned = planEntries(payload.steps, "plan");
        if (attributes.replan) {
          // 续规划是追加：保留已完成轮次的步骤，再记录决策与本轮计划。
          const round = Number(attributes.iteration ?? 0) || 0;
          const decision = String(attributes.decision ?? "");
          steps = [...steps, decisionStep(round, decision, planned.length > 0)];
          steps = planned.reduce((acc, entry) => upsert(acc, entry.id, entry.tool, entry), steps);
        } else {
          steps = [...steps.filter((step) => step.kind === "plan"), ...planned];
        }
        break;
      }
      case "execution.step.started":
        if (id) steps = upsert(steps, id, tool, { status: "running" });
        break;
      case "execution.step.succeeded":
        if (id) {
          steps = upsert(steps, id, tool, {
            status: "completed",
            durationMs: typeof payload.latency_ms === "number" ? Math.max(0, payload.latency_ms) : undefined,
            detail,
            ...receipt,
          });
        }
        break;
      case "execution.step.failed":
        if (id) {
          steps = upsert(steps, id, tool, {
            status: "failed",
            durationMs: typeof payload.latency_ms === "number" ? Math.max(0, payload.latency_ms) : undefined,
            detail: detail || "工具执行失败",
            ...receipt,
          });
        }
        break;
      case "execution.step.skipped":
        if (id) steps = upsert(steps, id, tool, { status: "skipped", detail, ...receipt });
        break;
      case "execution.step.cancelled":
        if (id) steps = upsert(steps, id, tool, { status: "skipped", detail: detail || "已取消" });
        break;
      case "execution.step.waiting_approval":
      case "execution.step.waiting_input":
        if (id) steps = upsert(steps, id, tool, { status: "waiting", detail });
        break;
      case "execution.question.asked":
        if (id) {
          steps = upsert(steps, id, tool || "ask_user", {
            status: "waiting",
            detail: String(payload.question ?? "") || undefined,
          });
        }
        break;
      default:
        break;
    }
  }
  return steps;
}

/** Latest usage record of a run, if the gateway reported one. */
export function processUsage(events: RunEventItem[]): ChatUsage | undefined {
  let usage: ChatUsage | undefined;
  for (const event of events) {
    if (event.event_type !== "execution.usage.reported") continue;
    const payload = event.payload ?? {};
    usage = {
      model: String(payload.model ?? "") || undefined,
      promptTokens: Number(payload.prompt_tokens ?? 0),
      completionTokens: Number(payload.completion_tokens ?? 0),
    };
  }
  return usage;
}

/**
 * Rebuild the context bill from persisted ``run_events``.
 *
 * Persisted events keep the same numeric shape as ``context.bill`` but use the
 * ``execution.context.bill`` type and wrap fields in ``payload``. Older runs have
 * no bill at all — callers must treat ``null`` as "not recorded", never as zero.
 */
export function contextBillFromRunEvents(events: RunEventItem[]): ContextBill | null {
  let bill: ContextBill | null = null;
  for (const event of events) {
    if (event.event_type !== "execution.context.bill") continue;
    const payload = (event.payload ?? {}) as Record<string, unknown>;
    const coverage = payload.coverage === "model_request"
      ? "model_request"
      : payload.coverage === "bundle_only"
        ? "bundle_only"
        : "legacy";
    const sections = Array.isArray(payload.sections)
      ? (payload.sections as Record<string, unknown>[]).map((section) => ({
          section: String(section.section ?? ""),
          items: Number(section.items ?? 0),
          tokens: Number(section.tokens ?? 0),
          budgetTokens: Number(section.budget_tokens ?? 0),
          dropped: Number(section.dropped ?? 0),
          truncated: Boolean(section.truncated),
          reasons: Array.isArray(section.reasons) ? section.reasons.map(String) : [],
        }))
      : [];
    const attachments = Array.isArray(payload.attachments)
      ? (payload.attachments as Record<string, unknown>[]).map((item) => ({
          id: String(item.id ?? ""),
          kind: String(item.kind ?? "file") as ContextItemReceipt["kind"],
          label: String(item.label ?? ""),
          status: String(item.status ?? "included") as ContextItemReceipt["status"],
          ...(item.reason_code ? { reasonCode: String(item.reason_code) } : {}),
          ...(typeof item.estimated_tokens === "number"
            ? { estimatedTokens: item.estimated_tokens }
            : {}),
        }))
      : [];
    bill = {
      ...(payload.model ? { model: String(payload.model) } : {}),
      tokens: Number(payload.tokens ?? 0),
      budgetTokens: Number(payload.budget_tokens ?? 0),
      truncated: Boolean(payload.truncated),
      sections,
      coverage,
      ...(payload.estimate_method ? { estimateMethod: String(payload.estimate_method) } : {}),
      ...(attachments.length ? { attachments } : {}),
    };
  }
  return bill;
}

/**
 * Rebuild call-level snapshots from persisted ``run_events``.
 *
 * Only summaries are stored in the event; per-item receipts live behind the
 * snapshot API. An empty list means "this run recorded no snapshot", which is
 * different from "the budget was fine".
 */
export function contextSnapshotsFromRunEvents(events: RunEventItem[]): ContextSnapshotSummary[] {
  const byId = new Map<string, ContextSnapshotSummary>();
  for (const event of events) {
    if (event.event_type !== "execution.context.snapshot") continue;
    const payload = (event.payload ?? {}) as Record<string, unknown>;
    const snapshotId = String(payload.snapshot_id ?? "");
    if (!snapshotId) continue;
    // 同一快照可能被重复广播或分批补齐：新事件只覆盖它确实带上的字段，
    // 缺字段时沿用已有值，不能把「未知」写成 0。
    const previous = byId.get(snapshotId);
    byId.set(snapshotId, {
      snapshotId,
      phase:
        payload.phase === undefined ? previous?.phase ?? "answer" : String(payload.phase),
      attempt:
        payload.attempt === undefined ? previous?.attempt ?? 1 : Number(payload.attempt),
      model: payload.model === undefined ? previous?.model ?? "" : String(payload.model),
      coverage:
        payload.coverage === undefined
          ? previous?.coverage ?? "model_request"
          : String(payload.coverage),
      estimateMethod:
        payload.estimate_method === undefined
          ? previous?.estimateMethod ?? ""
          : String(payload.estimate_method),
      estimatedInputTokens:
        payload.estimated_input_tokens === undefined
          ? previous?.estimatedInputTokens ?? 0
          : Number(payload.estimated_input_tokens),
      budgetTokens:
        payload.budget_tokens === undefined
          ? previous?.budgetTokens ?? 0
          : Number(payload.budget_tokens),
      contextWindow: previous?.contextWindow ?? 0,
      maxOutputTokens: previous?.maxOutputTokens ?? 0,
      truncated:
        payload.truncated === undefined
          ? previous?.truncated ?? false
          : Boolean(payload.truncated),
      includedCount:
        payload.included_count === undefined
          ? previous?.includedCount ?? 0
          : Number(payload.included_count),
      omittedCount:
        payload.omitted_count === undefined
          ? previous?.omittedCount ?? 0
          : Number(payload.omitted_count),
    });
  }
  return [...byId.values()];
}

export function usageFromEvent(event: AgentStreamEvent): ChatUsage | undefined {
  if (event.type !== "usage") return undefined;
  return {
    model: event.model,
    promptTokens: event.prompt_tokens,
    completionTokens: event.completion_tokens,
  };
}

export function formatDuration(value: number): string {
  return value < 1000 ? `${Math.round(value)}ms` : `${(value / 1000).toFixed(1)}s`;
}

export function processStateText(step: ChatProcessStep): string {
  switch (step.status) {
    case "completed":
      return "完成";
    case "running":
      return "执行中";
    case "retrying":
      return "重试中";
    case "uncertain":
      return "结果未知";
    case "failed":
      return "失败";
    case "waiting":
      return "等待回答";
    case "skipped":
      return "跳过";
    default:
      return "等待执行";
  }
}

export function processGlyph(step: ChatProcessStep): string {
  switch (step.status) {
    case "completed":
      return "✓";
    case "failed":
      return "!";
    case "waiting":
      return "?";
    case "retrying":
      return "›";
    case "uncertain":
      return "?";
    case "running":
      return "›";
    case "skipped":
      return "–";
    default:
      return "·";
  }
}

/** 交付物回执：只包含服务端 publish_artifact 真的返回的字段。 */
export interface ArtifactReceipt {
  id: string;
  name: string;
  filename: string;
  version: number;
  sizeBytes: number;
  mediaType: string;
}

/**
 * 从步骤回执里识别交付物。
 *
 * `publish_artifact` 的返回值是 JSON 对象，被 `tool_result_summary` 截断后
 * 可能不再是合法 JSON；解析失败就返回 null，让界面退回普通回执，而不是
 * 凭文件名猜一个产物。
 */
export function artifactFromStep(step: ChatProcessStep): ArtifactReceipt | null {
  if (step.status !== "completed") return null;
  if (!/publish_artifact/i.test(step.tool)) return null;
  const raw = (step.summary ?? "").trim();
  if (!raw.startsWith("{") || !raw.endsWith("}")) return null;
  let parsed: unknown;
  try {
    parsed = JSON.parse(raw);
  } catch {
    return null;
  }
  if (!parsed || typeof parsed !== "object") return null;
  const record = parsed as Record<string, unknown>;
  const name = String(record.name ?? "").trim();
  const filename = String(record.filename ?? "").trim();
  if (!name && !filename) return null;
  const version = Number(record.version ?? 0);
  const sizeBytes = Number(record.size_bytes ?? 0);
  return {
    id: String(record.id ?? ""),
    name: name || filename,
    filename,
    version: Number.isFinite(version) ? version : 0,
    sizeBytes: Number.isFinite(sizeBytes) ? sizeBytes : 0,
    mediaType: String(record.media_type ?? ""),
  };
}
