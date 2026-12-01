import type { DataSourceItem, ModelUsageReport, ToolApproval, ToolExecution } from "../types";
import { emptyState, esc, fmtTime } from "../ui";
import { adminHead, adminInsight, adminPanel, adminStats, adminTabs, executionChip } from "./admin";

export interface MonitorInput {
  days: number;
  usage: ModelUsageReport | null;
  executions: ToolExecution[];
  approvals: ToolApproval[];
  sources: DataSourceItem[];
  loading: boolean;
  error: string | null;
}

const DAY_TABS = [7, 14, 30, 90].map((days) => ({ id: String(days), label: `${days} 天` }));

function usageMetrics(usage: ModelUsageReport | null): { calls: number; ok: number; rate: string; latency: number; tokens: number } {
  if (!usage) return { calls: 0, ok: 0, rate: "—", latency: 0, tokens: 0 };
  const ok = usage.items.reduce((sum, item) => sum + item.ok_calls, 0);
  const tokens = usage.total_prompt_tokens + usage.total_completion_tokens;
  // 后端按 (purpose, model) 返回的是 latency_ms 总和，不是单次均值。
  const totalLatency = usage.items.reduce((sum, item) => sum + item.latency_ms, 0);
  return {
    calls: usage.total_calls,
    ok,
    rate: usage.total_calls > 0 ? `${((ok / usage.total_calls) * 100).toFixed(1)}%` : "—",
    latency: usage.total_calls > 0 ? Math.round(totalLatency / usage.total_calls) : 0,
    tokens,
  };
}

function usageTable(usage: ModelUsageReport | null): string {
  if (!usage || usage.items.length === 0) {
    return emptyState("当前窗口没有模型调用", "换一个时间范围，或先运行一次问答");
  }
  return `<table class="tbl admin-table">
    <thead><tr><th>用途</th><th>模型</th><th>调用</th><th>成功率</th><th>平均耗时</th><th>输入 / 输出 Token</th></tr></thead>
    <tbody>${usage.items
      .map((item) => {
        const rate = item.calls > 0 ? `${((item.ok_calls / item.calls) * 100).toFixed(1)}%` : "—";
        const avg = item.calls > 0 ? Math.round(item.latency_ms / item.calls) : 0;
        return `<tr>
          <td>${esc(item.purpose || "—")}</td>
          <td class="mono">${esc(item.model || "—")}</td>
          <td class="num">${item.calls}</td>
          <td class="num">${rate}</td>
          <td class="num">${avg} ms</td>
          <td class="num">${item.prompt_tokens} / ${item.completion_tokens}</td>
        </tr>`;
      })
      .join("")}</tbody>
  </table>`;
}

function alertsPanel(input: MonitorInput): string {
  const brokenSources = input.sources.filter((source) => source.last_error || source.status !== "active");
  const failed = input.executions.filter((execution) => execution.status === "failed");
  const pending = input.approvals.filter((approval) => approval.status === "pending");
  const total = brokenSources.length + failed.length + pending.length;

  if (total === 0) {
    return adminPanel(
      "异常摘要",
      `<div class="panel-body">${emptyState("没有需要立刻处理的异常", "数据源、工具执行与审批队列都正常")}</div>`,
      "0 项",
    );
  }

  return adminPanel(
    "异常摘要",
    `<div class="admin-list">
      ${
        pending.length > 0
          ? `<button class="admin-row selectable" type="button" data-nav="approvals">
              <div class="admin-row-main">
                <div class="task-name">${pending.length} 个工具调用在等待审批</div>
                <div class="task-sub">${esc(pending.slice(0, 3).map((approval) => approval.tool_name).join("、"))}${pending.length > 3 ? " 等" : ""}</div>
              </div>
              <div class="admin-row-actions"><span class="admin-link">去处理 →</span></div>
            </button>`
          : ""
      }
      ${
        failed.length > 0
          ? `<div class="admin-row">
              <div class="admin-row-main">
                <div class="task-name">${failed.length} 次工具执行失败</div>
                <div class="task-sub">${esc(failed.slice(0, 3).map((execution) => `${execution.tool_name}：${execution.error || "未知错误"}`).join("；"))}</div>
              </div>
              <div class="admin-row-actions">${executionChip("failed")}</div>
            </div>`
          : ""
      }
      ${
        brokenSources.length > 0
          ? `<div class="admin-row">
              <div class="admin-row-main">
                <div class="task-name">${brokenSources.length} 个数据源异常或暂停</div>
                <div class="task-sub">${esc(brokenSources.slice(0, 3).map((source) => `${source.name}（${source.status}）${source.last_error ? `：${source.last_error}` : ""}`).join("；"))}</div>
              </div>
              <div class="admin-row-actions"><span class="chip danger">需要检查</span></div>
            </div>`
          : ""
      }
    </div>`,
    `${total} 项`,
  );
}

export function renderMonitor(input: MonitorInput): string {
  const metrics = usageMetrics(input.usage);
  const failed = input.executions.filter((execution) => execution.status === "failed");
  const brokenSources = input.sources.filter((source) => source.last_error || source.status !== "active");
  const pendingApprovals = input.approvals.filter((approval) => approval.status === "pending");
  const topModel = input.usage?.items[0];

  return `${adminHead(
    "运行监控",
    "模型用量、工具执行与数据源健康；异常会合并成一条处理清单。",
    `<button class="btn" type="button" data-refresh>刷新</button>
     <button class="btn" type="button" data-monitor-export>导出报告</button>`,
  )}

  ${input.error ? `<div class="io-block danger admin-error">${esc(input.error)}</div>` : ""}

  ${
    brokenSources.length + failed.length + pendingApprovals.length > 0
      ? adminInsight(
          `近 ${input.days} 天${[
            brokenSources.length > 0 ? `${brokenSources.length} 个数据源异常` : "",
            failed.length > 0 ? `${failed.length} 次工具失败` : "",
            pendingApprovals.length > 0 ? `${pendingApprovals.length} 个待审批` : "",
          ].filter(Boolean).join("、")}，已合并到下方处理清单。`,
          "warn",
        )
      : metrics.calls > 0
        ? adminInsight(
            `近 ${input.days} 天 ${metrics.calls} 次模型调用，成功率 ${metrics.rate}${topModel?.model ? `，主要消耗来自 ${topModel.model}` : ""}。`,
            "ok",
          )
        : adminInsight("当前时间窗还没有调用记录；换一个范围，或先从工作台发起一次任务。")
  }

  ${adminTabs(DAY_TABS, String(input.days), "data-monitor-days")}

  ${adminStats([
    { label: "模型调用", value: metrics.calls },
    { label: "成功率", value: metrics.rate, tone: metrics.calls > 0 && metrics.ok === metrics.calls ? "ok" : undefined },
    { label: "平均耗时", value: metrics.calls > 0 ? `${metrics.latency} ms` : "—" },
    { label: "Token 合计", value: metrics.tokens.toLocaleString("zh-CN") },
  ])}

  <div class="admin-split">
    ${adminPanel(
      "模型用量",
      `<div class="panel-body admin-table-wrap">${input.loading ? `<div class="muted-box">正在读取用量……</div>` : usageTable(input.usage)}</div>`,
      `最近 ${input.days} 天`,
    )}
    ${adminPanel(
      "工具执行",
      input.executions.length === 0
        ? emptyState("还没有工具执行", "Agent 调用工具后，这里会显示最近记录")
        : `<div class="admin-list">
            ${input.executions
              .slice(0, 12)
              .map(
                (execution) => `<div class="admin-row">
                  <div class="admin-row-main">
                    <div class="task-name">${esc(execution.tool_name)}</div>
                    <div class="task-sub">${esc(fmtTime(execution.created_at))} · ${execution.duration_ms ? `${execution.duration_ms} ms` : "耗时未知"}${execution.error ? ` · ${esc(execution.error)}` : ""}</div>
                  </div>
                  <div class="admin-row-actions">${executionChip(execution.status)}</div>
                </div>`,
              )
              .join("")}
          </div>`,
      `最近 ${input.executions.length} 条`,
    )}
  </div>

  ${alertsPanel(input)}

  <p class="table-foot">用量为近实时统计（约 5-30 分钟延迟）；失败 ${failed.length} 次 · 数据源 ${input.sources.length} 个 · 更新时间 ${esc(fmtTime(new Date().toISOString()))}</p>`;
}
