import { useCallback, useEffect, useState } from "react";

import { api } from "../../api";
import { formatDateTime } from "../../lib/format";
import type { DataSource, ModelUsageReport, ToolApproval, ToolExecution } from "../../types";
import {
  ContentPanel,
  DataRow,
  EmptyHint,
  PageHeader,
  PrimaryButton,
  StatePill,
} from "../content";
import { Icon } from "../Icon";
import type { Notify } from "../Toast";

/**
 * 服务健康：跨来源的健康巡检，只回答「哪里出问题了、该去哪个页面处理」。
 *
 * 明细的唯一归属：模型用量与成本在「Token 与成本」，数据源在「数据源」，
 * 工具注册在「MCP 工具」，审批队列在「审批中心」。这里只保留判断与跳转。
 */
export function MonitorPage({ notify }: { notify: Notify }) {
  const [usage, setUsage] = useState<ModelUsageReport | null>(null);
  const [days, setDays] = useState(7);
  const [sources, setSources] = useState<DataSource[]>([]);
  const [executions, setExecutions] = useState<ToolExecution[]>([]);
  const [approvals, setApprovals] = useState<ToolApproval[]>([]);

  const loadUsage = useCallback(async (range: number) => {
    setUsage(await api.modelUsage(range));
  }, []);

  const loadAll = useCallback(async (range: number) => {
    const [report, sourceList, executionList, approvalList] = await Promise.all([
      api.modelUsage(range),
      api.dataSources(),
      api.toolExecutions(50),
      api.toolApprovals(),
    ]);
    setUsage(report);
    setSources(sourceList);
    setExecutions(executionList);
    setApprovals(approvalList);
  }, []);

  useEffect(() => {
    void loadAll(days).catch((error: unknown) =>
      notify(error instanceof Error ? error.message : "加载服务健康失败"),
    );
    // 首次加载使用默认区间，之后由时间选择器触发。
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [loadAll, notify]);

  async function changeDays(range: number) {
    setDays(range);
    try {
      await loadUsage(range);
    } catch (error) {
      notify(error instanceof Error ? error.message : "加载模型用量失败");
    }
  }

  const failedSources = sources.filter((source) => source.last_error);
  const pending = approvals.filter((approval) => approval.status === "pending");
  const failedExecutions = executions.filter((execution) => execution.status === "failed");
  const okCalls = usage?.items.reduce((sum, item) => sum + item.ok_calls, 0) ?? 0;
  const successRate = usage && usage.total_calls > 0 ? Math.round((okCalls / usage.total_calls) * 1000) / 10 : 0;
  const averageLatency = usage && usage.total_calls > 0
    ? Math.round(usage.items.reduce((sum, item) => sum + item.latency_ms * item.calls, 0) / usage.total_calls)
    : 0;
  const alerts = failedSources.length + pending.length + failedExecutions.length;
  const activeSources = sources.filter((source) => source.status === "active" && !source.last_error).length;
  const failedToolCount = failedExecutions.length;

  function navigate(view: string) {
    window.dispatchEvent(new CustomEvent("ipx:navigate", { detail: { view } }));
  }

  function exportReport() {
    const report = {
      generated_at: new Date().toISOString(),
      days,
      usage,
      health: {
        model_success_rate: successRate,
        average_latency_ms: averageLatency,
        active_sources: activeSources,
        total_sources: sources.length,
        failed_executions: failedToolCount,
        pending_approvals: pending.length,
      },
      alerts: [
        ...failedSources.map((source) => ({ kind: "datasource", name: source.name, error: source.last_error })),
        ...failedExecutions.map((execution) => ({ kind: "tool", name: execution.tool_name, error: execution.error })),
        ...pending.map((approval) => ({ kind: "approval", name: approval.tool_name, created_at: approval.created_at })),
      ],
    };
    const blob = new Blob([JSON.stringify(report, null, 2)], { type: "application/json" });
    const url = URL.createObjectURL(blob);
    const anchor = document.createElement("a");
    anchor.href = url;
    anchor.download = `ipx-health-${new Date().toISOString().slice(0, 10)}.json`;
    anchor.click();
    URL.revokeObjectURL(url);
    notify("健康报告已导出");
  }

  return (
    <section className="cx-admin">
      <PageHeader
        title="服务健康"
        subtitle="模型网关、工具、数据源与审批队列的巡检结果；明细在各自页面，这里只做判断与跳转。"
        actions={
          <>
            <select
              className="usage-days"
              value={days}
              aria-label="统计区间"
              onChange={(event) => void changeDays(Number(event.target.value))}
            >
              <option value={7}>近 7 天</option>
              <option value={14}>近 14 天</option>
              <option value={30}>近 30 天</option>
              <option value={90}>近 90 天</option>
            </select>
            <PrimaryButton onClick={exportReport}>
              <Icon name="download" size={15} />
              导出报告
            </PrimaryButton>
          </>
        }
      />

      <div className="cx-admin-stats">
        <div className="cx-admin-stat">
          <span>模型调用</span>
          <strong>{usage ? usage.total_calls.toLocaleString() : "—"}</strong>
          <em>近 {days} 天</em>
        </div>
        <div className="cx-admin-stat">
          <span>成功率</span>
          <strong>{usage ? `${successRate}%` : "—"}</strong>
          <em>{okCalls.toLocaleString()} 次成功</em>
        </div>
        <div className="cx-admin-stat">
          <span>平均耗时</span>
          <strong>{usage ? `${averageLatency} ms` : "—"}</strong>
          <em>模型响应</em>
        </div>
        <div className="cx-admin-stat">
          <span>待处理告警</span>
          <strong>{alerts}</strong>
          <em>审批、同步与工具失败</em>
        </div>
      </div>

      <div className="cx-layout">
        <div className="cx-stack">
          <ContentPanel title="服务健康" detail="每张卡片指向对应页面的权威数据。">
            <div className="cx-admin-health">
              <div className="cx-admin-health-card">
                <strong>模型网关</strong>
                <small>{usage ? `${usage.total_calls.toLocaleString()} 次调用 · ${averageLatency} ms` : "暂无用量"}</small>
                <StatePill label={successRate >= 95 ? "正常" : "需关注"} tone={successRate >= 95 ? "ok" : "warn"} />
                <button type="button" className="cx-link" onClick={() => navigate("costs")}>
                  查看用量与成本 →
                </button>
              </div>
              <div className="cx-admin-health-card">
                <strong>数据源同步</strong>
                <small>{activeSources} / {sources.length} 个来源正常</small>
                <StatePill label={failedSources.length === 0 ? "正常" : `${failedSources.length} 个异常`} tone={failedSources.length === 0 ? "ok" : "bad"} />
                <button type="button" className="cx-link" onClick={() => navigate("datasources")}>
                  查看数据源 →
                </button>
              </div>
              <div className="cx-admin-health-card">
                <strong>工具执行</strong>
                <small>{executions.length} 次最近调用 · 失败 {failedToolCount}</small>
                <StatePill label={failedToolCount === 0 ? "正常" : "需关注"} tone={failedToolCount === 0 ? "ok" : "bad"} />
                <button type="button" className="cx-link" onClick={() => navigate("market")}>
                  查看工具注册 →
                </button>
              </div>
              <div className="cx-admin-health-card">
                <strong>审批队列</strong>
                <small>{pending.length} 项高风险操作等待处理</small>
                <StatePill label={pending.length === 0 ? "正常" : "待处理"} tone={pending.length === 0 ? "ok" : "warn"} />
                <button type="button" className="cx-link" onClick={() => navigate("approvals")}>
                  查看审批中心 →
                </button>
              </div>
            </div>
          </ContentPanel>
        </div>

        <div className="cx-stack">
          <ContentPanel title="需要处理的异常" detail="自动聚合值得处理的变化，按类型跳转到处理页面。">
            <div className="cx-stack-sm">
              {failedSources.slice(0, 3).map((source) => (
                <DataRow
                  key={source.id}
                  name={`同步失败 · ${source.name}`}
                  detail={source.last_error ?? "数据源同步异常"}
                  state="异常"
                  tone="bad"
                  action="修复"
                  onAction={() => navigate("datasources")}
                />
              ))}
              {failedExecutions.slice(0, 3).map((execution) => (
                <DataRow
                  key={execution.id}
                  name={`工具失败 · ${execution.tool_name}`}
                  detail={`${formatDateTime(execution.created_at)} · ${execution.error || "执行失败"}`}
                  state="异常"
                  tone="bad"
                  action="定位"
                  onAction={() => navigate("market")}
                />
              ))}
              {pending.slice(0, 3).map((approval) => (
                <DataRow
                  key={approval.id}
                  name={`待审批 · ${approval.tool_name}`}
                  detail={`${approval.requested_email || "申请人"} · 到期 ${formatDateTime(approval.expires_at)}`}
                  state="待处理"
                  tone="warn"
                  action="审批"
                  onAction={() => navigate("approvals")}
                />
              ))}
              {alerts === 0 ? <EmptyHint>没有需要处理的异常。</EmptyHint> : null}
            </div>
          </ContentPanel>
        </div>
      </div>
    </section>
  );
}
