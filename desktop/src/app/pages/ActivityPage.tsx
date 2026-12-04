import { useCallback, useEffect, useState, type MouseEvent } from "react";

import type { AgentRunSummary, InboxResponse } from "../../types";
import { fmtTime } from "../../ui";
import { client } from "../api";
import { useNavigate } from "../router";
import { PageHead } from "../ui";

type ActivityFilter = "all" | "approval" | "question" | "failure" | "run";

export function ActivityPage() {
  const [runs, setRuns] = useState<AgentRunSummary[]>([]);
  const [inbox, setInbox] = useState<InboxResponse | null>(null);
  const [filter, setFilter] = useState<ActivityFilter>("all");
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const navigate = useNavigate();

  const load = useCallback(async (alive: () => boolean = () => true) => {
    setLoading(true);
    const [runResult, inboxResult] = await Promise.allSettled([
      client.request<AgentRunSummary[]>("/agent/runs?limit=50"),
      client.request<InboxResponse>("/inbox"),
    ]);
    if (!alive()) return;
    if (runResult.status === "fulfilled") setRuns(runResult.value);
    if (inboxResult.status === "fulfilled") setInbox(inboxResult.value);
    const failure = runResult.status === "rejected" ? runResult.reason : inboxResult.status === "rejected" ? inboxResult.reason : null;
    setError(failure ? (failure instanceof Error ? failure.message : String(failure)) : null);
    setLoading(false);
  }, []);

  useEffect(() => {
    let live = true;
    void load(() => live);
    return () => { live = false; };
  }, [load]);

  const items = [
    ...(inbox?.items ?? []).map((item) => ({
      id: `inbox-${item.id}`, kind: item.kind, title: item.title, detail: item.subtitle,
      at: item.created_at, runId: item.run_id, approval: item.kind === "approval",
    })),
    ...runs.map((run) => ({
      id: `run-${run.id}`, kind: "run", title: run.question || "（无问题描述）",
      detail: `${run.agent_name || "自动路由"} · ${run.step_count} 步`, at: run.created_at,
      runId: run.id, approval: false,
    })),
  ].filter((item) => filter === "all" || item.kind === filter)
    .sort((a, b) => new Date(b.at).getTime() - new Date(a.at).getTime());

  function onClick(event: MouseEvent<HTMLElement>) {
    const target = event.target as HTMLElement;
    const filterButton = target.closest<HTMLElement>("[data-activity-filter]");
    if (filterButton?.dataset.activityFilter) {
      setFilter(filterButton.dataset.activityFilter as ActivityFilter);
      return;
    }
    if (target.closest("[data-activity-refresh]")) { void load(); return; }
    const row = target.closest<HTMLElement>("[data-activity-run]");
    if (row?.dataset.activityRun) navigate(row.dataset.activityApproval === "true" ? "inbox" : "task-detail", row.dataset.activityRun);
  }

  return <section className="view active" data-panel="activity" onClick={onClick} aria-busy={loading}>
    <PageHead
      title="活动"
      description="聚合需要你处理的审批、待确认、失败与最近的 Agent 运行。"
      actions={<>
        <button className="btn" type="button" data-activity-refresh>刷新</button>
      </>}
    />
    {error && <p className="form-error" role="alert">{error}</p>}
    <div className="tabs ep-tabs">{([ ["all", "全部"], ["approval", "审批"], ["question", "待确认"], ["failure", "失败"], ["run", "运行"] ] as const).map(([id,label]) => <button key={id} className={`tab${filter === id ? " active" : ""}`} type="button" data-activity-filter={id}>{label}</button>)}</div>
    <div className="note"><strong>当前可用范围</strong><p>活动流聚合「需要你」与最近 Agent 运行；文档、成员和系统配置变更事件尚未进入此视图。</p></div>
    <section className="panel"><div className="panel-head"><h2>时间线</h2><span className="more">{items.length}</span></div>
      {loading && items.length === 0 ? <div className="panel-body">正在加载活动…</div> : items.length === 0 ? <div className="panel-body"><div className="empty-state"><strong>暂无活动</strong><p>运行任务或产生审批后会出现在这里</p></div></div> : items.map((item) => <button key={item.id} className="ep-row" type="button" data-activity-run={item.runId ?? ""} data-activity-approval={String(item.approval)}>
        <span className="ep-row-main"><strong>{item.title}</strong><small>{item.detail}</small></span><span className="ep-row-side"><span className="chip">{item.kind}</span><small>{fmtTime(item.at)}</small></span>
      </button>)}
    </section>
  </section>;
}
