import { useCallback, useEffect, useState, type ReactNode } from "react";

import type {
  DataSourceItem,
  ModelUsageReport,
  ToolApproval,
  ToolExecution,
} from "../../types";
import { fmtTime } from "../../ui";
import { client } from "../api";
import { goBack, useNavigate } from "../router";
import type { ViewName } from "../../router";

/**
 * 运行监控。
 *
 * 四张健康卡、用量表与异常列表的标记与经典界面一致。React 负责并发拉四个
 * 来源、记住时间窗口，并接切换天数、刷新、导出 JSON 的交互。
 */
const DAY_TABS = [7, 14, 30, 90].map((days) => ({ id: String(days), label: `${days} 天` }));

const SPARK = (
  <svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth={1.7} strokeLinejoin="round" aria-hidden="true">
    <path d="M11 3.5l1.7 4.6 4.6 1.7-4.6 1.7L11 16.1 9.3 11.5 4.7 9.8l4.6-1.7z" />
    <path d="M18.4 15.2l.7 1.9 1.9.7-1.9.7-.7 1.9-.7-1.9-1.9-.7 1.9-.7z" />
  </svg>
);

const EXECUTION_STATUS: Record<string, { label: string; tone: string }> = {
  waiting_approval: { label: "等待审批", tone: "warn" },
  running: { label: "执行中", tone: "brand" },
  completed: { label: "已完成", tone: "ok" },
  failed: { label: "失败", tone: "danger" },
  rejected: { label: "已拒绝", tone: "danger" },
  expired: { label: "已过期", tone: "" },
};

function ExecutionChip({ status }: { status?: string | null }) {
  const key = status ?? "";
  if (!key) return null;
  const meta = EXECUTION_STATUS[key] ?? { label: key, tone: "" };
  return <span className={`chip${meta.tone ? ` ${meta.tone}` : ""}`}>{meta.label}</span>;
}

function Empty({ title, hint }: { title: string; hint: string }) {
  return (
    <div className="empty">
      <div className="empty-mark">
        <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth={1.7}>
          <path d="M4 6h16M4 12h16M4 18h10" />
        </svg>
      </div>
      <strong>{title}</strong>
      <p>{hint}</p>
    </div>
  );
}

function AdminHead({ title, desc, actions, onMore }: {
  title: string;
  desc: string;
  actions: ReactNode;
  onMore: () => void;
}) {
  return (
    <div className="page-head admin-head">
      <div className="admin-head-main">
        <div className="admin-eyebrow">
          <span className="admin-eyebrow-glyph">{SPARK}</span>
          扩展中心 · 智能管理
        </div>
        <div className="admin-title-line">
          <h1>{title}</h1>
          <span className="admin-scope"><i></i>租户级</span>
        </div>
        <p>{desc}</p>
      </div>
      <div className="actions admin-actions">
        <button className="btn ghost" type="button" data-nav="more" onClick={onMore}>← 返回</button>
        {actions}
      </div>
    </div>
  );
}

function AdminInsight({ text, tone = "info" }: { text: string; tone?: "info" | "warn" | "ok" }) {
  const label = tone === "warn" ? "需要关注" : tone === "ok" ? "运行良好" : "智能提示";
  return (
    <div className={`admin-insight${tone === "info" ? "" : ` is-${tone}`}`}>
      <span className="admin-insight-glyph">{SPARK}</span>
      <div className="admin-insight-copy"><strong>{label}</strong><span>{text}</span></div>
    </div>
  );
}

function AdminStats({ cells }: { cells: { label: string; value: string | number; tone?: "danger" | "ok" }[] }) {
  const hasValue = cells.some((cell) => {
    const numeric = typeof cell.value === "number" ? cell.value : Number.parseFloat(String(cell.value));
    return !Number.isFinite(numeric) || numeric !== 0;
  });
  if (!hasValue) return null;
  return (
    <div className="stat-row admin-stats">
      {cells.map((cell) => (
        <div key={cell.label} className={`stat-cell${cell.tone ? ` is-${cell.tone}` : ""}`}>
          <span>{cell.label}</span>
          <strong style={cell.tone ? { color: `var(--${cell.tone})` } : undefined}>{cell.value}</strong>
        </div>
      ))}
    </div>
  );
}

function AdminPanel({ title, actions, children }: { title: string; actions?: string; children: ReactNode }) {
  return (
    <section className="panel">
      <div className="panel-head"><h2>{title}</h2>{actions ? <span className="more">{actions}</span> : null}</div>
      {children}
    </section>
  );
}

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

function UsageTable({ usage }: { usage: ModelUsageReport | null }) {
  if (!usage || usage.items.length === 0) {
    return <Empty title="当前窗口没有模型调用" hint="换一个时间范围，或先运行一次问答" />;
  }
  return (
    <table className="tbl admin-table">
      <thead>
        <tr><th>用途</th><th>模型</th><th>调用</th><th>成功率</th><th>平均耗时</th><th>输入 / 输出 Token</th></tr>
      </thead>
      <tbody>
        {usage.items.map((item, index) => {
          const rate = item.calls > 0 ? `${((item.ok_calls / item.calls) * 100).toFixed(1)}%` : "—";
          const avg = item.calls > 0 ? Math.round(item.latency_ms / item.calls) : 0;
          return (
            <tr key={`${item.purpose}-${item.model}-${index}`}>
              <td>{item.purpose || "—"}</td>
              <td className="mono">{item.model || "—"}</td>
              <td className="num">{item.calls}</td>
              <td className="num">{rate}</td>
              <td className="num">{avg} ms</td>
              <td className="num">{item.prompt_tokens} / {item.completion_tokens}</td>
            </tr>
          );
        })}
      </tbody>
    </table>
  );
}

function AlertsPanel({ executions, approvals, sources, onNavigate }: {
  executions: ToolExecution[];
  approvals: ToolApproval[];
  sources: DataSourceItem[];
  onNavigate: (view: ViewName) => void;
}) {
  const brokenSources = sources.filter((source) => source.last_error || source.status !== "active");
  const failed = executions.filter((execution) => execution.status === "failed");
  const pending = approvals.filter((approval) => approval.status === "pending");
  const total = brokenSources.length + failed.length + pending.length;

  if (total === 0) {
    return (
      <AdminPanel title="异常摘要" actions="0 项">
        <div className="panel-body">
          <Empty title="没有需要立刻处理的异常" hint="数据源、工具执行与审批队列都正常" />
        </div>
      </AdminPanel>
    );
  }

  return (
    <AdminPanel title="异常摘要" actions={`${total} 项`}>
      <div className="admin-list">
        {pending.length > 0 ? (
          <button className="admin-row selectable" type="button" data-nav="approvals" onClick={() => onNavigate("approvals")}>
            <div className="admin-row-main">
              <div className="task-name">{pending.length} 个工具调用在等待审批</div>
              <div className="task-sub">
                {pending.slice(0, 3).map((approval) => approval.tool_name).join("、")}{pending.length > 3 ? " 等" : ""}
              </div>
            </div>
            <div className="admin-row-actions"><span className="admin-link">去处理 →</span></div>
          </button>
        ) : null}
        {failed.length > 0 ? (
          <div className="admin-row">
            <div className="admin-row-main">
              <div className="task-name">{failed.length} 次工具执行失败</div>
              <div className="task-sub">
                {failed.slice(0, 3).map((execution) => `${execution.tool_name}：${execution.error || "未知错误"}`).join("；")}
              </div>
            </div>
            <div className="admin-row-actions"><ExecutionChip status="failed" /></div>
          </div>
        ) : null}
        {brokenSources.length > 0 ? (
          <div className="admin-row">
            <div className="admin-row-main">
              <div className="task-name">{brokenSources.length} 个数据源异常或暂停</div>
              <div className="task-sub">
                {brokenSources
                  .slice(0, 3)
                  .map((source) => `${source.name}（${source.status}）${source.last_error ? `：${source.last_error}` : ""}`)
                  .join("；")}
              </div>
            </div>
            <div className="admin-row-actions"><span className="chip danger">需要检查</span></div>
          </div>
        ) : null}
      </div>
    </AdminPanel>
  );
}

export function MonitorPage() {
  const navigate = useNavigate();
  const [days, setDays] = useState(7);
  const [usage, setUsage] = useState<ModelUsageReport | null>(null);
  const [executions, setExecutions] = useState<ToolExecution[]>([]);
  const [approvals, setApprovals] = useState<ToolApproval[]>([]);
  const [sources, setSources] = useState<DataSourceItem[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  const load = useCallback(async (window: number, alive: () => boolean = () => true) => {
    setLoading(true);
    try {
      const [usageReport, tools, pending, dataSources] = await Promise.all([
        client.request<ModelUsageReport>(`/model-usage?days=${window}`),
        client.request<ToolExecution[]>("/tool-executions?limit=50"),
        client.request<ToolApproval[]>("/tool-approvals"),
        client.request<DataSourceItem[]>("/data-sources"),
      ]);
      if (!alive()) return;
      setUsage(usageReport);
      setExecutions(tools);
      setApprovals(pending);
      setSources(dataSources);
      setError(null);
    } catch (cause) {
      if (alive()) setError(cause instanceof Error ? cause.message : String(cause));
    } finally {
      if (alive()) setLoading(false);
    }
  }, []);

  useEffect(() => {
    let live = true;
    void load(days, () => live);
    return () => {
      live = false;
    };
  }, [days, load]);

  function exportReport() {
    const report = { generated_at: new Date().toISOString(), days, usage, executions, approvals, sources };
    const blob = new Blob([JSON.stringify(report, null, 2)], { type: "application/json" });
    const url = URL.createObjectURL(blob);
    const link = document.createElement("a");
    link.href = url;
    link.download = `ipx-monitor-${days}d.json`;
    link.click();
    URL.revokeObjectURL(url);
  }

  const metrics = usageMetrics(usage);
  const failed = executions.filter((execution) => execution.status === "failed");
  const brokenSources = sources.filter((source) => source.last_error || source.status !== "active");
  const pendingApprovals = approvals.filter((approval) => approval.status === "pending");
  const topModel = usage?.items[0];

  return (
    <section className="view active" data-panel="monitor">
      <AdminHead
        title="运行监控"
        desc="模型用量、工具执行与数据源健康；异常会合并成一条处理清单。"
        onMore={() => goBack("more")}
        actions={
          <>
            <button className="btn" type="button" data-refresh onClick={() => void load(days)}>刷新</button>
            <button className="btn" type="button" data-monitor-export onClick={exportReport}>导出报告</button>
          </>
        }
      />

      {error ? <div className="io-block danger admin-error">{error}</div> : null}

      {brokenSources.length + failed.length + pendingApprovals.length > 0 ? (
        <AdminInsight
          tone="warn"
          text={`近 ${days} 天${[
            brokenSources.length > 0 ? `${brokenSources.length} 个数据源异常` : "",
            failed.length > 0 ? `${failed.length} 次工具失败` : "",
            pendingApprovals.length > 0 ? `${pendingApprovals.length} 个待审批` : "",
          ].filter(Boolean).join("、")}，已合并到下方处理清单。`}
        />
      ) : metrics.calls > 0 ? (
        <AdminInsight
          tone="ok"
          text={`近 ${days} 天 ${metrics.calls} 次模型调用，成功率 ${metrics.rate}${topModel?.model ? `，主要消耗来自 ${topModel.model}` : ""}。`}
        />
      ) : (
        <AdminInsight text="当前时间窗还没有调用记录；换一个范围，或先从工作台发起一次任务。" />
      )}

      <div className="tabs admin-tabs">
        {DAY_TABS.map((tab) => (
          <button
            key={tab.id}
            className={`tab${tab.id === String(days) ? " active" : ""}`}
            type="button"
            data-monitor-days={tab.id}
            onClick={() => {
              const next = Number(tab.id);
              if (Number.isFinite(next) && next > 0) setDays(next);
            }}
          >
            {tab.label}
          </button>
        ))}
      </div>

      <AdminStats
        cells={[
          { label: "模型调用", value: metrics.calls },
          { label: "成功率", value: metrics.rate, tone: metrics.calls > 0 && metrics.ok === metrics.calls ? "ok" : undefined },
          { label: "平均耗时", value: metrics.calls > 0 ? `${metrics.latency} ms` : "—" },
          { label: "Token 合计", value: metrics.tokens.toLocaleString("zh-CN") },
        ]}
      />

      <div className="admin-split">
        <AdminPanel title="模型用量" actions={`最近 ${days} 天`}>
          <div className="panel-body admin-table-wrap">
            {loading ? <div className="muted-box">正在读取用量……</div> : <UsageTable usage={usage} />}
          </div>
        </AdminPanel>
        <AdminPanel title="工具执行" actions={`最近 ${executions.length} 条`}>
          {executions.length === 0 ? (
            <Empty title="还没有工具执行" hint="Agent 调用工具后，这里会显示最近记录" />
          ) : (
            <div className="admin-list">
              {executions.slice(0, 12).map((execution) => (
                <div key={execution.id} className="admin-row">
                  <div className="admin-row-main">
                    <div className="task-name">{execution.tool_name}</div>
                    <div className="task-sub">
                      {fmtTime(execution.created_at)} · {execution.duration_ms ? `${execution.duration_ms} ms` : "耗时未知"}
                      {execution.error ? ` · ${execution.error}` : ""}
                    </div>
                  </div>
                  <div className="admin-row-actions"><ExecutionChip status={execution.status} /></div>
                </div>
              ))}
            </div>
          )}
        </AdminPanel>
      </div>

      <AlertsPanel
        executions={executions}
        approvals={approvals}
        sources={sources}
        onNavigate={(view) => navigate(view)}
      />

      <p className="table-foot">
        用量为近实时统计（约 5-30 分钟延迟）；失败 {failed.length} 次 · 数据源 {sources.length} 个 · 更新时间 {fmtTime(new Date().toISOString())}
      </p>
    </section>
  );
}
