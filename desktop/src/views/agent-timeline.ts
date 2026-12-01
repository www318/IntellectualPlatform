import type {
  AgentRunDetail,
  AgentRunSummary,
  AgentToolExecution,
  AgentToolLedger,
  CostEntry,
  RunEventItem,
} from "../types";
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
  ledger: AgentToolLedger | null;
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

function argumentSummary(execution: AgentToolExecution): string {
  return Object.entries(execution.arguments)
    .map(([key, value]) => `${key}=${value}`)
    .join(" · ");
}

function reconcileForm(runId: string, execution: AgentToolExecution): string {
  return `<form class="admin-form tool-reconcile" data-form="tool-reconcile" data-run-id="${esc(runId)}" data-execution-id="${esc(execution.id)}">
    <label class="span-2">核对依据
      <textarea name="note" rows="2" required minlength="4" maxlength="1000" placeholder="例如：飞书回执显示消息已送达；或远端日志没有这次请求"></textarea>
    </label>
    <label class="span-2">核对结论
      <select name="outcome">
        <option value="succeeded">确认已成功（远端已生效，重放这条回执）</option>
        <option value="no_side_effect">确认无副作用（可安全重试这次调用）</option>
      </select>
    </label>
    <div class="admin-form-actions">
      <button class="btn primary" type="submit">提交核对</button>
    </div>
    <p class="admin-hint">核对会写入审计；确认无副作用后删除调用声明，让重试可以重新执行这一步。</p>
  </form>`;
}

function ledgerItem(runId: string, execution: AgentToolExecution): string {
  const uncertain = execution.status === "STARTED" || execution.status === "UNCERTAIN";
  const args = argumentSummary(execution);
  const reconciliation = execution.reconciliation;
  return `<li class="tool-ledger-item${uncertain ? " uncertain" : ""}">
    <div class="tool-ledger-head">
      <span class="tool-ledger-step mono">${esc(execution.tool_call_id || execution.tool_name)}</span>
      <b class="mono">${esc(execution.tool_name)}</b>
      ${statusChip(execution.status)}
      <span class="tool-ledger-time">${esc(fmtTime(execution.updated_at || execution.created_at))}</span>
    </div>
    <div class="tool-ledger-meta">
      <span>幂等键 <code>${esc(execution.idempotency_key.slice(0, 16))}…</code></span>
      <span>参数指纹 <code>${esc(execution.arguments_sha256.slice(0, 12))}…</code></span>
      <span>尝试 ${execution.attempt_count} 次</span>
    </div>
    ${args ? `<div class="tool-ledger-line">参数 <code>${esc(args.slice(0, 300))}${args.length > 300 ? "…" : ""}</code></div>` : ""}
    ${execution.error ? `<div class="tool-ledger-line danger">${esc(execution.error.slice(0, 240))}</div>` : ""}
    ${execution.result_summary ? `<div class="tool-ledger-line">回执 <code>${esc(execution.result_summary)}</code></div>` : ""}
    ${
      reconciliation
        ? `<div class="tool-ledger-line">人工核对 · ${
            reconciliation.outcome === "succeeded" ? "确认已成功" : "确认无副作用"
          } · ${esc(reconciliation.note)} · ${esc(fmtTime(reconciliation.at))}</div>`
        : ""
    }
    ${uncertain ? reconcileForm(runId, execution) : ""}
  </li>`;
}

function ledgerPanel(ledger: AgentToolLedger | null, runId: string | null): string {
  const executions = ledger?.executions ?? [];
  if (!runId) return `<div class="muted-box">选择运行后查看工具执行账本。</div>`;
  if (executions.length === 0) {
    return `<div class="muted-box">没有待核对或已记录的工具调用。</div>`;
  }
  return `<ul class="tool-ledger">${executions
    .map((execution) => ledgerItem(runId, execution))
    .join("")}</ul>`;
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
  const uncertain = input.ledger?.uncertain_count ?? 0;
  const retryable = ["failed", "cancelled", "canceled", "dispatch_failed"].includes(status);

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
        ${
          retryable && input.runId
            ? `<button class="btn sm" type="button" data-timeline-retry="${esc(input.runId)}" ${
                uncertain > 0 ? "disabled" : ""
              } title="${uncertain > 0 ? "先核对结果不确定的工具调用" : "从计划检查点继续"}">重试运行</button>`
            : ""
        }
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

          <section class="panel">
            <div class="panel-head">
              <h2>工具执行账本</h2>
              <span class="more">${uncertain > 0 ? `${uncertain} 条待核对` : "无待核对调用"}</span>
            </div>
            <div class="panel-body">${ledgerPanel(input.ledger, input.runId)}</div>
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
