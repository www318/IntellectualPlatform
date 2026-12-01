/**
 * Observable execution process shown inside an Agent answer.
 *
 * The runtime already emits plan/step/question/usage events for every run.
 * This module turns those events (live SSE or persisted run events) into the
 * timeline rendered above the answer: which tools, RAG lookups, MCP servers and
 * sub-agents were involved, plus their status and latency.
 */
import type {
  AgentStreamEvent,
  ChatProcessKind,
  ChatProcessStatus,
  ChatProcessStep,
  ChatUsage,
  RunEventItem,
} from "./types";
import { esc } from "./ui";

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

const BADGES: Record<ChatProcessKind, string> = {
  retrieval: "RAG",
  mcp: "MCP",
  agent: "Agent",
  web: "Web",
  workspace: "文件",
  tool: "工具",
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

/** Apply one live SSE event to the running timeline. */
export function reduceAgentEvent(
  steps: ChatProcessStep[] | undefined,
  event: AgentStreamEvent,
): ChatProcessStep[] {
  const current = steps ?? [];
  if (event.type === "plan" && Array.isArray(event.steps)) {
    return event.steps.map((step, index) => {
      const planned = makeStep(step.step_id || `plan-${index}`, step.tool || "", "pending");
      return step.agent_name
        ? { ...planned, label: `Agent · ${step.agent_name}`, kind: "agent" as const, detail: step.tool || undefined }
        : planned;
    });
  }
  if (event.type === "step_started" && event.step_id) {
    return upsert(current, event.step_id, event.tool || "", {
      status: "running",
      ...(event.agent_name ? { label: `Agent · ${event.agent_name}`, kind: "agent" as const, detail: event.tool || undefined } : {}),
    });
  }
  if (event.type === "step_finished" && event.step_id) {
    return upsert(current, event.step_id, event.tool || "", {
      status: statusOf(event.status),
      durationMs: event.duration_ms,
      detail: event.error || undefined,
      ...(event.agent_name ? { label: `Agent · ${event.agent_name}`, kind: "agent" as const } : {}),
    });
  }
  if (event.type === "question" && event.step_id) {
    return upsert(current, event.step_id, event.tool || "ask_user", {
      status: "waiting",
      detail: event.question || undefined,
    });
  }
  return current;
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
    switch (event.event_type) {
      case "execution.plan.created": {
        const planned = Array.isArray(payload.steps) ? payload.steps : [];
        steps = planned
          .filter((step): step is Record<string, unknown> => typeof step === "object" && step !== null)
          .map((step, index) => {
            const planned = makeStep(
              String(step.step_id ?? `plan-${index}`),
              String(step.tool ?? ""),
              "pending",
            );
            return step.agent_name
              ? { ...planned, label: `Agent · ${String(step.agent_name)}`, kind: "agent" as const, detail: planned.tool }
              : planned;
          });
        break;
      }
      case "execution.step.started":
        if (id) steps = upsert(steps, id, tool, { status: "running" });
        break;
      case "execution.step.succeeded":
        if (id) {
          steps = upsert(steps, id, tool, {
            status: "completed",
            durationMs: Number(payload.latency_ms ?? 0) || undefined,
            detail,
          });
        }
        break;
      case "execution.step.failed":
        if (id) {
          steps = upsert(steps, id, tool, {
            status: "failed",
            durationMs: Number(payload.latency_ms ?? 0) || undefined,
            detail: detail || "工具执行失败",
          });
        }
        break;
      case "execution.step.skipped":
        if (id) steps = upsert(steps, id, tool, { status: "skipped", detail });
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

export function usageFromEvent(event: AgentStreamEvent): ChatUsage | undefined {
  if (event.type !== "usage") return undefined;
  return {
    model: event.model,
    promptTokens: event.prompt_tokens,
    completionTokens: event.completion_tokens,
  };
}

function formatDuration(value: number): string {
  return value < 1000 ? `${Math.round(value)}ms` : `${(value / 1000).toFixed(1)}s`;
}

function stateText(step: ChatProcessStep): string {
  switch (step.status) {
    case "completed":
      return "完成";
    case "running":
      return "执行中";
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

function stepGlyph(step: ChatProcessStep): string {
  switch (step.status) {
    case "completed":
      return "✓";
    case "failed":
      return "!";
    case "waiting":
      return "?";
    case "running":
      return "›";
    case "skipped":
      return "–";
    default:
      return "·";
  }
}

function renderStep(step: ChatProcessStep): string {
  const meta: string[] = [];
  if (step.tool) {
    meta.push(`<code class="proc-tool" title="${esc(step.tool)}">${esc(step.tool)}</code>`);
  }
  meta.push(`<span class="proc-state ${step.status}">${stateText(step)}</span>`);
  const duration = step.durationMs
    ? `<span class="proc-duration">${formatDuration(step.durationMs)}</span>`
    : "";
  return `<li class="proc-step ${step.status}">
    <span class="proc-marker" aria-hidden="true">${stepGlyph(step)}</span>
    <div class="proc-body">
      <div class="proc-line">
        <span class="proc-label">${esc(step.label)}</span>
        <span class="proc-badge ${step.kind}">${BADGES[step.kind]}</span>
        ${duration}
      </div>
      <div class="proc-meta">${meta.join('<span class="proc-sep">·</span>')}</div>
      ${step.detail ? `<div class="proc-detail">${esc(step.detail)}</div>` : ""}
    </div>
  </li>`;
}

/** Render the collapsible "执行过程" card shown above an Agent answer. */
export function renderProcess(
  steps: ChatProcessStep[] | undefined,
  options: {
    streaming?: boolean;
    usage?: ChatUsage;
    agentLabel?: string;
    modelLabel?: string;
  } = {},
): string {
  const items = steps ?? [];
  if (items.length === 0 && !options.streaming) return "";

  const counts: Record<ChatProcessKind, number> = {
    retrieval: 0,
    mcp: 0,
    agent: 0,
    web: 0,
    workspace: 0,
    tool: 0,
  };
  for (const step of items) counts[step.kind] += 1;
  const failedCount = items.filter((step) => step.status === "failed").length;

  const summary: string[] = [
    options.streaming ? "执行中" : failedCount > 0 ? "已结束" : "已完成",
  ];
  if (items.length > 0) summary.push(`${items.length} 步`);
  else summary.push("正在规划步骤");
  if (counts.retrieval) summary.push(`检索 ${counts.retrieval}`);
  if (counts.mcp) summary.push(`MCP ${counts.mcp}`);
  if (counts.agent) summary.push(`Agent ${counts.agent}`);
  if (counts.web) summary.push(`网页 ${counts.web}`);
  if (counts.workspace) summary.push(`文件 ${counts.workspace}`);
  if (failedCount > 0) summary.push(`${failedCount} 步失败`);
  const summaryHtml = summary
    .map((part) =>
      part.includes("失败")
        ? `<span class="proc-sub-error">${esc(part)}</span>`
        : esc(part),
    )
    .join(" · ");

  const rows = items.length
    ? items.map((step) => renderStep(step)).join("")
    : `<li class="proc-step proc-step--ghost">
        <span class="proc-marker" aria-hidden="true">…</span>
        <div class="proc-body">
          <div class="proc-line">
            <span class="proc-label">正在理解问题并规划步骤</span>
            <span class="typing-dots" aria-hidden="true"><i></i><i></i><i></i></span>
          </div>
        </div>
      </li>`;

  const model = options.usage?.model || options.modelLabel;
  const tokens =
    (options.usage?.promptTokens ?? 0) + (options.usage?.completionTokens ?? 0);
  const foot: string[] = [];
  if (options.agentLabel) {
    foot.push(`<span class="proc-foot-item"><b>Agent</b>${esc(options.agentLabel)}</span>`);
  }
  if (model) {
    foot.push(`<span class="proc-foot-item"><b>模型</b>${esc(model)}</span>`);
  }
  if (tokens > 0) {
    foot.push(`<span class="proc-foot-item">${tokens.toLocaleString()} tokens</span>`);
  }

  const icon = options.streaming
    ? `<span class="proc-spinner" aria-hidden="true"></span>`
    : failedCount > 0
      ? `<span class="proc-check failed" aria-hidden="true">!</span>`
      : `<span class="proc-check" aria-hidden="true">✓</span>`;

  return `<details class="proc${options.streaming ? " proc--live" : ""}"${options.streaming ? " open" : ""}>
    <summary title="执行记录来自运行事件，不包含模型内部隐藏推理">
      <span class="proc-status">${icon}</span>
      <span class="proc-heading">
        <span class="proc-title">执行过程</span>
        <span class="proc-sub">${summaryHtml}</span>
      </span>
      <span class="proc-caret" aria-hidden="true">›</span>
    </summary>
    <ol class="proc-list">${rows}</ol>
    ${foot.length > 0 ? `<div class="proc-foot">${foot.join("")}</div>` : ""}
  </details>`;
}
