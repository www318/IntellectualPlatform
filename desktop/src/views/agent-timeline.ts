import type { AgentRunDetail, AgentRunSummary, CostEntry, RunEventItem } from "../types";
import { emptyState, esc, fmtDuration, fmtTime, statusChip, statusMeta } from "../ui";
import {
  costByRun,
  eventLabel,
  eventSummary,
  formatAmount,
  formatRunDuration,
  isActiveRunStatus,
  usageTotals,
} from "./agent-shared";
import { renderGuidanceVerify } from "./web-guidance";

export interface AgentTimelineInput {
  runs: AgentRunSummary[];
  runId: string | null;
  detail: AgentRunDetail | null;
  events: RunEventItem[];
  terminal: boolean;
  costs: CostEntry[];
  loading: boolean;
  error: string | null;
  updatedAt: number | null;
}

function runTone(status: string): string {
  if (status === "failed" || status === "cancelled" || status === "canceled") return "error";
  if (status === "waiting_approval" || status === "waiting_input" || status === "paused") return "waiting";
  if (status === "queued" || status === "running" || status === "in_progress") return "running";
  return "done";
}

function eventTone(type: string): string {
  if (/failed|error|cancelled/.test(type)) return "failed";
  if (/waiting/.test(type)) return "waiting";
  if (/succeeded|completed|answer\.ready/.test(type)) return "done";
  return "";
}

function runList(input: AgentTimelineInput): string {
  if (input.runs.length === 0) {
    return `<div class="agent-run-list-empty">还没有运行记录</div>`;
  }
  return input.runs
    .map((run) => {
      const title = run.question?.trim() || run.id.slice(0, 8);
      return `<button class="agent-run-item${run.id === input.runId ? " active" : ""}" type="button" data-timeline-run="${esc(run.id)}">
        <span class="agent-run-dot ${runTone(run.status)}" aria-hidden="true"></span>
        <span class="agent-run-main">
          <span class="agent-run-title">${esc(title)}</span>
          <span class="agent-run-sub">${esc(run.agent_name || "自动路由")} · ${esc(fmtTime(run.updated_at))}</span>
        </span>
      </button>`;
    })
    .join("");
}

function currentActivity(detail: AgentRunDetail | null, events: RunEventItem[]): string {
  const pending = detail?.steps.find((step) =>
    ["running", "waiting_approval", "waiting_input", "paused"].includes(step.status),
  );
  if (pending) {
    return `${pending.tool_name} · ${statusMeta(pending.status).label}`;
  }
  const latest = [...events].sort((a, b) => b.aggregate_version - a.aggregate_version)[0];
  if (latest) {
    const summary = eventSummary(latest);
    return `${eventLabel(latest.event_type)}${summary ? ` · ${summary}` : ""}`;
  }
  if (detail) return `已结束 · ${statusMeta(detail.status).label}`;
  return "等待事件";
}

function eventsPanel(events: RunEventItem[]): string {
  if (events.length === 0) {
    return `<div class="muted-box">该运行还没有持久化事件，运行中会自动刷新。</div>`;
  }
  const ordered = [...events].sort((a, b) => a.aggregate_version - b.aggregate_version).slice(-200);
  return `<div class="agent-event-list">${ordered
    .map((event) => {
      const summary = eventSummary(event);
      const time = new Date(event.occurred_at).toLocaleTimeString("zh-CN", { hour12: false });
      return `<div class="agent-event ${eventTone(event.event_type)}">
        <span class="agent-event-time">${esc(time)}</span>
        <span class="agent-event-dot" aria-hidden="true"></span>
        <span class="agent-event-body">
          <span class="agent-event-title">${esc(eventLabel(event.event_type))}<span class="agent-event-seq">#${event.aggregate_version}</span></span>
          ${summary ? `<span class="agent-event-sub">${esc(summary)}</span>` : ""}
        </span>
      </div>`;
    })
    .join("")}</div>`;
}

function stepsPanel(detail: AgentRunDetail | null): string {
  const steps = detail ? [...detail.steps].sort((a, b) => a.step_index - b.step_index) : [];
  if (steps.length === 0) {
    return `<div class="muted-box">暂无工具步骤记录。</div>`;
  }
  return `<table class="tbl admin-table">
    <thead><tr><th>#</th><th>工具</th><th>状态</th><th>耗时</th><th>错误</th></tr></thead>
    <tbody>${steps
      .map(
        (step) => `<tr>
          <td class="mono">${step.step_index}</td>
          <td class="mono">${esc(step.tool_name)}</td>
          <td>${statusChip(step.status)}</td>
          <td class="mono">${esc(fmtDuration(step.created_at, step.completed_at))}</td>
          <td>${step.error ? esc(step.error.slice(0, 120)) : "—"}</td>
        </tr>`,
      )
      .join("")}</tbody>
  </table>`;
}

function detailPanel(input: AgentTimelineInput, summary: AgentRunSummary | undefined): string {
  const detail = input.detail;
  const title = summary?.question?.trim() || detail?.question?.trim() || "（无问题描述）";
  const status = detail?.status ?? summary?.status ?? "";
  const active = isActiveRunStatus(status);
  const tokens = usageTotals(input.events);
  const cost = input.runId ? costByRun(input.costs).get(input.runId) : undefined;
  const steps = detail?.steps.length ?? summary?.step_count ?? 0;
  const duration = formatRunDuration(summary?.created_at, active ? null : summary?.updated_at);

  return `<div class="agent-timeline-main">
    <div class="agent-timeline-head">
      <div class="agent-timeline-title">
        <h2>${esc(title)}</h2>
        <p>${esc((input.runId ?? "").slice(0, 8))} · ${esc(summary?.agent_name || "自动路由")} · ${esc(
          summary?.model || "平台默认模型",
        )} · ${esc(summary?.knowledge_base_name || "全部知识库")}${summary ? ` · ${esc(fmtTime(summary.created_at))}` : ""}</p>
      </div>
      <div class="agent-timeline-actions">
        ${status ? statusChip(status) : ""}
        <button class="btn sm" type="button" data-timeline-detail>任务详情</button>
      </div>
    </div>

    ${input.error ? `<div class="io-block danger admin-error">${esc(input.error)}</div>` : ""}

    ${
      input.loading && !detail
        ? `<div class="muted-box">正在读取运行详情与事件…</div>`
        : `<div class="agent-metrics">
            <div class="agent-metric"><span>总耗时</span><strong>${esc(duration)}</strong></div>
            <div class="agent-metric"><span>步骤</span><strong>${steps}</strong></div>
            <div class="agent-metric"><span>Token</span><strong>${tokens.total > 0 ? tokens.total.toLocaleString("zh-CN") : "—"}</strong></div>
            <div class="agent-metric"><span>成本</span><strong>${esc(
              cost ? formatAmount(cost.amount, cost.currency) : "—",
            )}</strong></div>
          </div>

          <div class="agent-current">
            <span class="agent-current-label">当前活动</span>
            <span class="agent-current-text">${esc(currentActivity(detail, input.events))}</span>
            <span class="agent-current-state">${esc(input.terminal ? "事件流已结束" : "实时刷新中")}</span>
          </div>

          <section class="panel">
            <div class="panel-head"><h2>执行事件</h2><span class="more">${input.events.length} 条</span></div>
            <div class="panel-body">${eventsPanel(input.events)}</div>
          </section>

          <section class="panel">
            <div class="panel-head"><h2>步骤</h2><span class="more">${steps} 步</span></div>
            <div class="panel-body admin-table-wrap">${stepsPanel(detail)}</div>
          </section>

          ${renderGuidanceVerify(input.events)}

          ${
            detail?.error
              ? `<section class="panel">
                  <div class="panel-head"><h2>失败原因</h2></div>
                  <div class="panel-body"><div class="io-block danger">${esc(detail.error)}</div></div>
                </section>`
              : ""
          }

          ${
            detail?.answer
              ? `<section class="panel">
                  <div class="panel-head"><h2>答案摘要</h2><span class="more">${detail.answer.length} 字</span></div>
                  <div class="panel-body"><div class="io-block">${esc(
                    detail.answer.length > 600 ? `${detail.answer.slice(0, 600)}…` : detail.answer,
                  )}</div></div>
                </section>`
              : ""
          }`
    }
  </div>`;
}

export function renderAgentTimeline(input: AgentTimelineInput): string {
  const summary = input.runs.find((run) => run.id === input.runId);

  return `<div class="page-head">
      <div>
        <h1>Agent Timeline</h1>
        <p>单个 Agent Run 的执行历史、当前活动与资源消耗；数据来自运行事件与成本记录。</p>
      </div>
      <div class="actions">
        <button class="btn" type="button" data-refresh>刷新</button>
        <button class="btn" type="button" data-nav="tasks">任务列表</button>
      </div>
    </div>

    ${input.runs.length === 0 && input.error ? `<div class="io-block danger admin-error">${esc(input.error)}</div>` : ""}

    ${
      input.runs.length === 0
        ? emptyState(
            input.loading ? "正在读取运行列表…" : "还没有运行记录",
            input.loading ? "正在请求最近 50 条 Agent 运行" : "先在任务中心发起一次任务，再回来查看时间线",
            `<button class="btn primary" type="button" data-nav="tasks">去任务中心</button>`,
          )
        : `<div class="agent-timeline">
            <aside class="agent-run-list" aria-label="最近运行">
              <div class="agent-run-list-head">
                <span>最近运行</span>
                <span>${input.runs.length}</span>
              </div>
              ${runList(input)}
            </aside>
            ${
              input.runId
                ? detailPanel(input, summary)
                : `<div class="agent-timeline-main">${emptyState("选择一条运行", "从左侧选择运行后查看事件与资源消耗")}</div>`
            }
          </div>`
    }

    <p class="table-foot">只读视图 · 运行中每 8 秒刷新 · 更新于 ${esc(
      input.updatedAt ? fmtTime(new Date(input.updatedAt).toISOString()) : "—",
    )}</p>`;
}
