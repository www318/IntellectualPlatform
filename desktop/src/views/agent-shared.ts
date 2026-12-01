import type { AgentRunSummary, CostEntry, RunEventItem, ToolApproval, ToolExecution } from "../types";

/** Agent Board / Timeline 共用的只读派生逻辑，不依赖 DOM。 */

export const AGENT_NEEDS_STATUSES = new Set(["waiting_approval", "waiting_input", "paused"]);
export const AGENT_WORKING_STATUSES = new Set(["queued", "running", "in_progress"]);
export const AGENT_DONE_STATUSES = new Set([
  "completed",
  "succeeded",
  "failed",
  "cancelled",
  "canceled",
]);

export interface BoardGroups {
  needsRuns: AgentRunSummary[];
  standaloneApprovals: ToolApproval[];
  working: AgentRunSummary[];
  done: AgentRunSummary[];
}

export function isActiveRunStatus(status: string | null | undefined): boolean {
  if (!status) return false;
  return AGENT_NEEDS_STATUSES.has(status) || AGENT_WORKING_STATUSES.has(status);
}

export function pendingApprovalsByRun(
  approvals: ToolApproval[],
  executions: ToolExecution[],
): Map<string, ToolApproval[]> {
  const runByExecution = new Map<string, string>();
  for (const execution of executions) {
    if (execution.id && execution.run_id) runByExecution.set(execution.id, execution.run_id);
  }
  const grouped = new Map<string, ToolApproval[]>();
  for (const approval of approvals) {
    if (approval.status !== "pending") continue;
    const runId = approval.execution_id ? runByExecution.get(approval.execution_id) : undefined;
    if (!runId) continue;
    const list = grouped.get(runId) ?? [];
    list.push(approval);
    grouped.set(runId, list);
  }
  return grouped;
}

export function latestExecutionByRun(executions: ToolExecution[]): Map<string, ToolExecution> {
  const latest = new Map<string, ToolExecution>();
  for (const execution of executions) {
    if (!execution.run_id) continue;
    const current = latest.get(execution.run_id);
    if (!current || compareTime(execution.created_at, current.created_at) > 0) {
      latest.set(execution.run_id, execution);
    }
  }
  return latest;
}

export function costByRun(costs: CostEntry[]): Map<string, { amount: number; currency: string }> {
  const totals = new Map<string, { amount: number; currency: string }>();
  for (const entry of costs) {
    if (!entry.agent_run_id) continue;
    const current = totals.get(entry.agent_run_id) ?? { amount: 0, currency: entry.currency || "" };
    current.amount += Number(entry.amount) || 0;
    if (!current.currency && entry.currency) current.currency = entry.currency;
    totals.set(entry.agent_run_id, current);
  }
  return totals;
}

export function usageTotals(events: RunEventItem[]): {
  prompt: number;
  completion: number;
  total: number;
} {
  let prompt = 0;
  let completion = 0;
  for (const event of events) {
    if (event.event_type !== "execution.usage.reported") continue;
    prompt += Number(event.payload?.prompt_tokens) || 0;
    completion += Number(event.payload?.completion_tokens) || 0;
  }
  return { prompt, completion, total: prompt + completion };
}

export function groupRuns(
  runs: AgentRunSummary[],
  approvals: ToolApproval[],
  executions: ToolExecution[],
): BoardGroups {
  const pendingByRun = pendingApprovalsByRun(approvals, executions);
  const runIds = new Set(runs.map((run) => run.id));
  const runByExecution = new Map<string, string>();
  for (const execution of executions) {
    if (execution.id && execution.run_id) runByExecution.set(execution.id, execution.run_id);
  }
  const needsRuns = runs
    .filter((run) => AGENT_NEEDS_STATUSES.has(run.status))
    .sort((a, b) => {
      const pendingDiff = Number(pendingByRun.has(b.id)) - Number(pendingByRun.has(a.id));
      return pendingDiff !== 0 ? pendingDiff : compareTime(b.updated_at, a.updated_at);
    });
  const working = runs
    .filter((run) => AGENT_WORKING_STATUSES.has(run.status))
    .sort((a, b) => compareTime(b.updated_at, a.updated_at));
  const done = runs
    .filter((run) => AGENT_DONE_STATUSES.has(run.status))
    .sort((a, b) => compareTime(b.updated_at, a.updated_at))
    .slice(0, 20);
  const standaloneApprovals = approvals.filter((approval) => {
    if (approval.status !== "pending") return false;
    const runId = runByExecution.get(approval.execution_id);
    return !runId || !runIds.has(runId);
  });
  return { needsRuns, standaloneApprovals, working, done };
}

export function formatAmount(amount: number, currency: string): string {
  if (!Number.isFinite(amount) || amount <= 0) return "—";
  const symbol =
    currency === "CNY" || currency === "RMB" || currency === "¥"
      ? "¥"
      : currency === "USD"
        ? "$"
        : currency === "EUR"
          ? "€"
          : currency
            ? `${currency} `
            : "¥";
  return `${symbol}${amount.toFixed(amount >= 100 ? 0 : 2)}`;
}

export function formatRunDuration(
  start: string | null | undefined,
  end: string | null | undefined,
  now: number = Date.now(),
): string {
  if (!start) return "—";
  const from = new Date(start).getTime();
  if (Number.isNaN(from)) return "—";
  const to = end ? new Date(end).getTime() : now;
  if (Number.isNaN(to) || to < from) return "—";
  const ms = to - from;
  if (ms < 1000) return `${Math.max(0, Math.round(ms))}ms`;
  if (ms < 60_000) return `${(ms / 1000).toFixed(1)}s`;
  const minutes = Math.floor(ms / 60_000);
  const seconds = Math.round((ms % 60_000) / 1000);
  if (minutes < 60) return `${minutes}m${String(seconds).padStart(2, "0")}s`;
  const hours = Math.floor(minutes / 60);
  return `${hours}h${String(minutes % 60).padStart(2, "0")}m`;
}

const EVENT_LABELS: Record<string, string> = {
  "execution.run.started": "开始执行",
  "execution.run.waiting_approval": "等待审批",
  "execution.run.waiting_input": "等待回答",
  "execution.run.succeeded": "执行成功",
  "execution.run.failed": "执行失败",
  "execution.run.cancelled": "已取消",
  "execution.step.started": "步骤开始",
  "execution.step.succeeded": "步骤成功",
  "execution.step.failed": "步骤失败",
  "execution.step.skipped": "步骤跳过",
  "execution.step.waiting_approval": "步骤等待审批",
  "execution.step.waiting_input": "步骤等待回答",
  "execution.step.cancelled": "步骤取消",
  "execution.question.asked": "Agent 提问",
  "execution.question.answered": "已回答",
  "execution.tool.started": "调用工具",
  "execution.tool.succeeded": "工具成功",
  "execution.tool.failed": "工具失败",
  "execution.plan.created": "生成计划",
  "execution.answer.ready": "答案就绪",
  "execution.usage.reported": "用量上报",
  "execution.message.created": "消息",
  "execution.harness.started": "启动 Harness",
  "execution.team.started": "团队开始",
  "execution.team.task.started": "团队任务开始",
  "execution.team.task.succeeded": "团队任务成功",
  "execution.team.task.failed": "团队任务失败",
  "execution.team.succeeded": "团队成功",
  "execution.team.failed": "团队失败",
  "execution.team.cancelled": "团队取消",
};

export function eventLabel(type: string): string {
  return EVENT_LABELS[type] ?? type.replace(/^execution\./, "");
}

export function eventSummary(event: RunEventItem): string {
  const payload = event.payload ?? {};
  const parts: string[] = [];
  if (payload.tool) parts.push(String(payload.tool));
  if (payload.step_id) parts.push(`步骤 ${String(payload.step_id)}`);
  if (Array.isArray(payload.steps)) parts.push(`${payload.steps.length} 个计划步骤`);
  if (typeof payload.latency_ms === "number") parts.push(`${payload.latency_ms} ms`);
  if (event.event_type === "execution.usage.reported") {
    const prompt = Number(payload.prompt_tokens) || 0;
    const completion = Number(payload.completion_tokens) || 0;
    if (payload.model) parts.push(String(payload.model));
    if (prompt + completion > 0) parts.push(`${prompt} / ${completion} tokens`);
  }
  if (payload.question) parts.push(clipText(String(payload.question), 90));
  if (typeof payload.answer === "string") parts.push(`${payload.answer.length} 字答案`);
  if (payload.error) parts.push(clipText(String(payload.error), 100));
  return parts.join(" · ");
}

function clipText(value: string, max: number): string {
  return value.length > max ? `${value.slice(0, max)}…` : value;
}

function compareTime(a: string | null | undefined, b: string | null | undefined): number {
  const left = a ? new Date(a).getTime() : 0;
  const right = b ? new Date(b).getTime() : 0;
  if (Number.isNaN(left) || Number.isNaN(right)) return 0;
  return left - right;
}
