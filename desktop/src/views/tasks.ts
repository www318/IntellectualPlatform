import type { AgentRunSummary } from "../types";
import { emptyState, esc, fmtTime, statusChip } from "../ui";

interface TasksInput {
  runs: AgentRunSummary[];
  filter: string;
}

const FILTERS = [
  { key: "all", label: "全部" },
  { key: "running", label: "运行中" },
  { key: "queued", label: "排队中" },
  { key: "completed", label: "已完成" },
  { key: "failed", label: "失败" },
];

const ACTIVE = new Set(["queued", "running", "waiting_approval"]);

function match(run: AgentRunSummary, filter: string): boolean {
  if (filter === "all") return true;
  if (filter === "running") return ACTIVE.has(run.status);
  return run.status === filter;
}

function row(run: AgentRunSummary): string {
  return `<button class="trow" type="button" data-run-id="${esc(run.id)}" aria-label="查看运行 ${esc(run.question || run.id)}">
    <span class="task-glyph">
      <svg width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M4 6h16M4 12h16M4 18h10"/></svg>
    </span>
    <span class="trow-main">
      <span class="task-name">${esc(run.question || "（无问题描述）")}</span>
      <span class="task-sub">${esc(run.id.slice(0, 8))} · ${run.step_count} 步</span>
    </span>
    <span class="who">${esc(run.agent_name || "自动路由")}</span>
    <span class="who col-kb">${esc(run.knowledge_base_name || "全部")}</span>
    <span class="who col-steps">${run.step_count}</span>
    <span>${statusChip(run.status)}</span>
    <span class="time">${esc(fmtTime(run.created_at))}</span>
  </button>`;
}

export function renderTasks(input: TasksInput): string {
  const running = input.runs.filter((run) => run.status === "running").length;
  const queued = input.runs.filter((run) => run.status === "queued").length;
  const completed = input.runs.filter((run) => run.status === "completed").length;
  const failed = input.runs.filter((run) => run.status === "failed").length;

  const visible = input.runs.filter((run) => match(run, input.filter));

  return `<div class="page-head">
      <div>
        <h1>任务中心</h1>
        <p>集中查看对话、Agent 与工作流的运行进度、结果和失败原因。</p>
      </div>
      <div class="actions">
        <button class="btn" type="button" data-refresh>刷新</button>
        <button class="btn primary" type="button" data-nav="chat">＋ 新建任务</button>
      </div>
    </div>

    ${input.runs.length > 0 ? `<div class="stat-row">
      <div class="stat-cell"><span>运行中</span><strong>${running}</strong></div>
      <div class="stat-cell"><span>排队中</span><strong>${queued}</strong></div>
      <div class="stat-cell"><span>已完成</span><strong>${completed}</strong></div>
      <div class="stat-cell"><span>失败</span><strong style="color:var(--danger)">${failed}</strong></div>
    </div>` : ""}

    <div class="tabs">
      ${FILTERS.map(
        (item) =>
          `<button class="tab${item.key === input.filter ? " active" : ""}" type="button" data-filter="${item.key}">${item.label}</button>`,
      ).join("")}
    </div>

    <section class="panel task-table">
      ${
        visible.length > 0
          ? visible.map(row).join("")
          : emptyState(
              input.runs.length === 0 ? "还没有任务记录" : "当前筛选下没有任务",
              input.runs.length === 0 ? "点击右上角「新建任务」即可开始" : `共 ${input.runs.length} 条记录，换一个筛选看看`,
            )
      }
    </section>

    <p class="table-foot">最近 ${input.runs.length} 条记录 · 更新于 ${esc(fmtTime(new Date().toISOString()))}</p>`;
}

export function runningCount(runs: AgentRunSummary[]): number {
  return runs.filter((run) => ACTIVE.has(run.status)).length;
}
