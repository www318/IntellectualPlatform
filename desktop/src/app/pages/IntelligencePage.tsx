import { useCallback, useEffect, useRef, useState, type FormEvent } from "react";

import type { DailyIntelligence } from "../../types";
import { fmtTime } from "../../ui";
import { client } from "../api";

function messageOf(cause: unknown): string {
  return cause instanceof Error ? cause.message : String(cause);
}

function today(): string {
  const date = new Date();
  const month = String(date.getMonth() + 1).padStart(2, "0");
  const day = String(date.getDate()).padStart(2, "0");
  return `${date.getFullYear()}-${month}-${day}`;
}

function emptyState(title: string, hint: string) {
  return <div className="empty">
    <div className="empty-mark">
      <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.7"><path d="M4 6h16M4 12h16M4 18h10" /></svg>
    </div>
    <strong>{title}</strong>
    <p>{hint}</p>
  </div>;
}

export function IntelligencePage() {
  const [report, setReport] = useState<DailyIntelligence | null>(null);
  const [date, setDate] = useState(today);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [refreshKey, setRefreshKey] = useState(0);
  const requestId = useRef(0);

  const load = useCallback(async (day: string, alive: () => boolean) => {
    const request = ++requestId.current;
    setLoading(true);
    setError(null);
    try {
      const value = await client.request<DailyIntelligence>(
        `/intelligence/daily${day ? `?date=${encodeURIComponent(day)}` : ""}`,
      );
      if (alive() && request === requestId.current) setReport(value);
    } catch (cause) {
      if (alive() && request === requestId.current) {
        setReport(null);
        setError(messageOf(cause));
      }
    } finally {
      if (alive() && request === requestId.current) setLoading(false);
    }
  }, []);

  useEffect(() => {
    let live = true;
    void load(date, () => live);
    return () => { live = false; };
  }, [load, date, refreshKey]);

  function submitDate(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const value = String(new FormData(event.currentTarget).get("date") ?? "").trim();
    setDate(value);
    setRefreshKey((current) => current + 1);
  }

  const dateForm = (
    <form className="ep-filter" onSubmit={submitDate}>
      <input type="date" name="date" defaultValue={date} />
      <button className="btn primary" type="submit">查看日报</button>
    </form>
  );

  return (
    <section className="view active" data-panel="intelligence">
      <header className="page-head">
        <div><h1>每日情报</h1><p>每天一页汇总 Agent、工作流、Token 成本与知识增长。</p></div>
        {!loading && report && (
          <div className="actions">
            <button className="btn" type="button" onClick={() => setRefreshKey((current) => current + 1)}>刷新</button>
          </div>
        )}
      </header>

      {dateForm}

      {loading ? (
        <section className="panel"><div className="panel-body ep-loading">加载中…</div></section>
      ) : !report ? (
        <>
          {error && <div className="ep-error" role="alert">{error}</div>}
          <section className="panel">
            <div className="panel-body">
              {emptyState("暂无日报", error ? "调整日期或稍后重试" : "选择日期查看当日汇总")}
            </div>
          </section>
        </>
      ) : (
        <>
          {error && <div className="ep-error" role="alert">{error}</div>}
          <div className="ep-kpi-grid">
            <div className="ep-kpi">
              <span>Agent 运行</span>
              <strong>{report.agents.total}</strong>
              <small>{Object.entries(report.agents.by_status ?? {}).map(([key, value]) => `${key} ${value}`).join(" · ") || "—"}</small>
            </div>
            <div className="ep-kpi">
              <span>工作流运行</span>
              <strong>{report.workflows.total}</strong>
              <small>{Object.entries(report.workflows.by_status ?? {}).map(([key, value]) => `${key} ${value}`).join(" · ") || "—"}</small>
            </div>
            <div className="ep-kpi">
              <span>Token</span>
              <strong>{report.tokens.prompt + report.tokens.completion}</strong>
              <small>输入 {report.tokens.prompt} / 输出 {report.tokens.completion}</small>
            </div>
            <div className="ep-kpi">
              <span>成本（USD）</span>
              <strong>{`$${Number(report.tokens.cost_usd).toFixed(4)}`}</strong>
              <small>当日模型消耗</small>
            </div>
            <div className="ep-kpi">
              <span>新增文档</span>
              <strong>{report.knowledge.new_documents}</strong>
              <small>知识库索引</small>
            </div>
          </div>

          <div className="ep-grid-2">
            <section className="panel ep-panel">
              <div className="panel-head"><h2>活跃 Agent</h2></div>
              {(report.top_agents ?? []).length === 0 ? (
                <p className="ep-muted">当日暂无运行</p>
              ) : (
                <div className="ep-table-wrap">
                  <table className="ep-table">
                    <thead><tr><th>Agent</th><th>运行数</th></tr></thead>
                    <tbody>
                      {(report.top_agents ?? []).map((agent) => (
                        <tr key={agent.name}><td>{agent.name}</td><td>{agent.runs}</td></tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              )}
            </section>
            <section className="panel ep-panel">
              <div className="panel-head"><h2>关键决策</h2></div>
              {(report.decisions ?? []).length === 0 ? (
                <p className="ep-muted">当日暂无决策记录</p>
              ) : (
                <div className="ep-table-wrap">
                  <table className="ep-table">
                    <thead><tr><th>动作</th><th>资源</th><th>ID</th><th>时间</th></tr></thead>
                    <tbody>
                      {(report.decisions ?? []).map((decision, index) => (
                        <tr key={`${decision.resource_id}-${index}`}>
                          <td>{decision.action}</td>
                          <td>{decision.resource_type}</td>
                          <td><code>{decision.resource_id}</code></td>
                          <td>{fmtTime(decision.created_at)}</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              )}
            </section>
          </div>
        </>
      )}
    </section>
  );
}
