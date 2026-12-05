import { useCallback, useEffect, useRef, useState, type FormEvent } from "react";

import type { DailyIntelligence } from "../../types";
import { fmtTime } from "../../ui";
import { client } from "../api";
import { Button, DataTable, EmptyState, ErrorState, Input, LoadingState, PageHead } from "../ui";

function messageOf(cause: unknown): string {
  return cause instanceof Error ? cause.message : String(cause);
}

function today(): string {
  const date = new Date();
  const month = String(date.getMonth() + 1).padStart(2, "0");
  const day = String(date.getDate()).padStart(2, "0");
  return `${date.getFullYear()}-${month}-${day}`;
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
      <Input type="date" name="date" aria-label="日报日期" defaultValue={date} />
      <Button variant="primary" type="submit">查看日报</Button>
    </form>
  );

  return (
    <section className="view active" data-panel="intelligence">
      <PageHead
        title="每日情报"
        description="每天一页汇总 Agent、工作流、Token 成本与知识增长。"
        actions={!loading && report ? (<>
          <Button onClick={() => setRefreshKey((current) => current + 1)}>刷新</Button>
        </>) : undefined}
      />

      {dateForm}

      {error && <ErrorState message={error} retry={() => setRefreshKey((current) => current + 1)} />}

      {loading ? (
        <section className="panel"><div className="panel-body"><LoadingState label="正在加载每日情报" rows={4} /></div></section>
      ) : !report ? (
        <section className="panel">
          <div className="panel-body">
            <EmptyState
              title="这一天还没有日报"
              description="选择有运行记录的日期，或确认当天的 Agent、工作流与知识索引任务已经完成。"
            />
          </div>
        </section>
      ) : (
        <>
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
                <div className="panel-body">
                  <EmptyState title="当日没有 Agent 运行" description="换一个日期，或先在 Agent 工作区发起一次运行。" />
                </div>
              ) : (
                <DataTable<DailyIntelligence["top_agents"][number]>
                  columns={[
                    { key: "name", header: "Agent", render: (agent) => agent.name },
                    { key: "runs", header: "运行数", render: (agent) => agent.runs },
                  ]}
                  rows={report.top_agents ?? []}
                  rowKey={(agent) => agent.name}
                />
              )}
            </section>
            <section className="panel ep-panel">
              <div className="panel-head"><h2>关键决策</h2></div>
              {(report.decisions ?? []).length === 0 ? (
                <div className="panel-body">
                  <EmptyState title="当日没有决策记录" description="审批、工具调用与资源变更产生决策后会汇总到这里。" />
                </div>
              ) : (
                <DataTable<DailyIntelligence["decisions"][number]>
                  columns={[
                    { key: "action", header: "动作", render: (decision) => decision.action },
                    { key: "resource_type", header: "资源", render: (decision) => decision.resource_type },
                    { key: "resource_id", header: "ID", render: (decision) => <code>{decision.resource_id}</code> },
                    { key: "created_at", header: "时间", render: (decision) => fmtTime(decision.created_at) },
                  ]}
                  rows={report.decisions ?? []}
                  rowKey={(decision, index) => `${decision.resource_id}-${index}`}
                />
              )}
            </section>
          </div>
        </>
      )}
    </section>
  );
}
