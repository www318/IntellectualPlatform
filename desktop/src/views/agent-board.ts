import type { AgentRunSummary, CostEntry, ToolApproval, ToolExecution } from "../types";
import { emptyState, esc, fmtTime, riskChip, statusChip, statusMeta } from "../ui";
import {
  costByRun,
  formatAmount,
  formatRunDuration,
  groupRuns,
  isActiveRunStatus,
  latestExecutionByRun,
  pendingApprovalsByRun,
} from "./agent-shared";

export interface AgentBoardInput {
  runs: AgentRunSummary[];
  approvals: ToolApproval[];
  executions: ToolExecution[];
  costs: CostEntry[];
  loading: boolean;
  error: string | null;
  updatedAt: number | null;
}

function activityText(
  run: AgentRunSummary,
  approvals: ToolApproval[],
  latest: ToolExecution | undefined,
): string {
  if (approvals.length > 0) {
    const tools = approvals.map((approval) => approval.tool_name).join("、");
    return `等待审批：${tools}`;
  }
  if (latest) {
    return latest.status === "running"
      ? `正在执行 ${latest.tool_name}`
      : `最近 ${latest.tool_name} · ${statusMeta(latest.status).label}`;
  }
  if (run.status === "queued") return "排队等待执行";
  if (run.status === "running") return "Agent 正在规划步骤";
  if (run.status === "waiting_approval") return "等待人工审批";
  if (run.status === "waiting_input") return "等待回答 Agent 的追问";
  return statusMeta(run.status).label;
}

function runCard(
  run: AgentRunSummary,
  approvals: ToolApproval[],
  latest: ToolExecution | undefined,
  cost: { amount: number; currency: string } | undefined,
): string {
  const title = run.question?.trim() || "（无问题描述）";
  const active = isActiveRunStatus(run.status);
  const duration = formatRunDuration(run.created_at, active ? null : run.updated_at);
  const meta = [
    run.agent_name || "自动路由",
    run.knowledge_base_name || "全部知识库",
    run.model || "默认模型",
  ]
    .map((item) => `<span>${esc(item)}</span>`)
    .join('<span class="agent-card-sep">·</span>');

  return `<article class="agent-card">
    <button class="agent-card-main" type="button" data-board-run="${esc(run.id)}" aria-label="查看运行时间线：${esc(title)}">
      <span class="agent-card-head">
        <span class="agent-card-title">${esc(title)}</span>
        ${statusChip(run.status)}
      </span>
      <span class="agent-card-meta">${meta}</span>
      <span class="agent-card-stats">
        <span>${run.step_count} 步</span>
        <span>${esc(duration)}</span>
        <span>${cost ? esc(formatAmount(cost.amount, cost.currency)) : "—"}</span>
      </span>
      <span class="agent-card-activity">${esc(activityText(run, approvals, latest))}</span>
    </button>
    <div class="agent-card-actions">
      <span class="agent-card-time">${esc(fmtTime(run.updated_at))}</span>
      <span class="agent-card-buttons">
        ${
          approvals.length > 0
            ? `<button class="btn sm" type="button" data-board-approval>去审批</button>`
            : ""
        }
        <button class="btn sm" type="button" data-board-detail="${esc(run.id)}">详情</button>
      </span>
    </div>
  </article>`;
}

function approvalCard(approval: ToolApproval): string {
  return `<article class="agent-card agent-card--approval">
    <div class="agent-card-main agent-card-main--static">
      <span class="agent-card-head">
        <span class="agent-card-title">审批：${esc(approval.tool_name)}</span>
        ${riskChip(approval.risk_level)}
      </span>
      <span class="agent-card-meta">
        <span>${esc(approval.requested_email || approval.requested_by || "未知请求人")}</span>
        <span class="agent-card-sep">·</span>
        <span>${esc(fmtTime(approval.created_at))}</span>
      </span>
      <span class="agent-card-stats">
        <span>执行 ${esc(approval.execution_id.slice(0, 8))}</span>
        <span>过期 ${esc(fmtTime(approval.expires_at))}</span>
      </span>
      <span class="agent-card-activity">该审批未关联到当前账号最近的运行，请到审批中心处理。</span>
    </div>
    <div class="agent-card-actions">
      <span class="agent-card-time">需要你的决定</span>
      <span class="agent-card-buttons">
        <button class="btn sm" type="button" data-board-approval>去审批</button>
      </span>
    </div>
  </article>`;
}

function column(
  title: string,
  hint: string,
  count: number,
  body: string,
): string {
  return `<section class="agent-col">
    <header class="agent-col-head">
      <div>
        <h2>${esc(title)}</h2>
        <p>${esc(hint)}</p>
      </div>
      <span class="agent-col-count">${count}</span>
    </header>
    <div class="agent-col-body">${body}</div>
  </section>`;
}

export function renderAgentBoard(input: AgentBoardInput): string {
  const { needsRuns, standaloneApprovals, working, done } = groupRuns(
    input.runs,
    input.approvals,
    input.executions,
  );
  const pendingByRun = pendingApprovalsByRun(input.approvals, input.executions);
  const latestByRun = latestExecutionByRun(input.executions);
  const costByRunId = costByRun(input.costs);
  const needsCount = needsRuns.length + standaloneApprovals.length;
  const empty = input.runs.length === 0 && input.approvals.length === 0;

  const needsBody = [
    ...needsRuns.map((run) =>
      runCard(run, pendingByRun.get(run.id) ?? [], latestByRun.get(run.id), costByRunId.get(run.id)),
    ),
    ...standaloneApprovals.map(approvalCard),
  ].join("");
  const workingBody = working
    .map((run) =>
      runCard(run, pendingByRun.get(run.id) ?? [], latestByRun.get(run.id), costByRunId.get(run.id)),
    )
    .join("");
  const doneBody = done
    .map((run) =>
      runCard(run, pendingByRun.get(run.id) ?? [], latestByRun.get(run.id), costByRunId.get(run.id)),
    )
    .join("");

  return `<div class="page-head">
      <div>
        <h1>Agent Board</h1>
        <p>直接投影现有运行与审批：谁在等你、谁在工作、谁已完成。状态与任务状态保持分离。</p>
      </div>
      <div class="actions">
        <button class="btn" type="button" data-refresh>刷新</button>
        <button class="btn" type="button" data-nav="tasks">任务列表</button>
      </div>
    </div>

    ${input.error ? `<div class="io-block danger admin-error">${esc(input.error)}</div>` : ""}

    ${
      empty
        ? emptyState(
            input.loading ? "正在读取 Agent 运行…" : "还没有 Agent 运行",
            input.loading ? "从运行列表、审批与工具执行聚合数据" : "先在任务中心发起一次任务，Board 会自动出现卡片",
            `<button class="btn primary" type="button" data-nav="tasks">去任务中心</button>`,
          )
        : `<div class="stat-row">
            <div class="stat-cell"><span>Needs You</span><strong>${needsCount}</strong></div>
            <div class="stat-cell"><span>Working</span><strong>${working.length}</strong></div>
            <div class="stat-cell"><span>Done</span><strong>${done.length}</strong></div>
          </div>

          <div class="agent-board">
            ${column(
              "Needs You",
              "等待审批、回答或人工介入",
              needsCount,
              needsBody ||
                emptyState("没有需要你处理的事项", "审批与待回答会自动出现在这里"),
            )}
            ${column(
              "Working",
              "排队中与正在执行的 Agent",
              working.length,
              workingBody ||
                emptyState("当前没有运行中的 Agent", "从工作台发起任务后会出现在这里"),
            )}
            ${column(
              "Done",
              "最近结束的运行",
              done.length,
              doneBody || emptyState("还没有完成的运行", "运行成功、失败或取消后会归档到这里"),
            )}
          </div>`
    }

    <p class="table-foot">数据来自运行、审批、工具执行与成本记录 · 只读视图 · 更新于 ${esc(
      input.updatedAt ? fmtTime(new Date(input.updatedAt).toISOString()) : "—",
    )}</p>`;
}
