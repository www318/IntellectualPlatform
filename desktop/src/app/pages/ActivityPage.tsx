import { useCallback, useEffect, useState } from "react";

import type { AgentRunSummary, InboxResponse } from "../../types";
import { fmtTime } from "../../ui";
import { client } from "../api";
import { useNavigate } from "../router";
import { DataTable, EmptyState, ErrorState, PageHead, Tabs, useLocalPagination } from "../ui";

type ActivityFilter = "all" | "approval" | "question" | "failure" | "run";

const KIND_LABEL: Record<string, string> = {
  run: "运行",
  approval: "审批",
  question: "待确认",
  failure: "失败",
};

const RUN_PAGE_SIZE = 50;

export function ActivityPage() {
  const [runs, setRuns] = useState<AgentRunSummary[]>([]);
  const [inbox, setInbox] = useState<InboxResponse | null>(null);
  const [filter, setFilter] = useState<ActivityFilter>("all");
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [nextRunOffset, setNextRunOffset] = useState<number | null>(null);
  const [loadingMoreRuns, setLoadingMoreRuns] = useState(false);
  const [moreRunsError, setMoreRunsError] = useState<string | null>(null);
  const navigate = useNavigate();

  const load = useCallback(async (alive: () => boolean = () => true) => {
    setLoading(true);
    setMoreRunsError(null);
    const [runResult, inboxResult] = await Promise.allSettled([
      client.request<AgentRunSummary[]>(`/agent/runs?limit=${RUN_PAGE_SIZE}`),
      client.request<InboxResponse>("/inbox"),
    ]);
    if (!alive()) return;
    if (runResult.status === "fulfilled") {
      setRuns(runResult.value);
      setNextRunOffset(runResult.value.length === RUN_PAGE_SIZE ? runResult.value.length : null);
    }
    if (inboxResult.status === "fulfilled") setInbox(inboxResult.value);
    const failure = runResult.status === "rejected" ? runResult.reason : inboxResult.status === "rejected" ? inboxResult.reason : null;
    setError(failure ? (failure instanceof Error ? failure.message : String(failure)) : null);
    setLoading(false);
  }, []);

  async function loadMoreRuns() {
    if (loadingMoreRuns || nextRunOffset === null) return;
    const offset = nextRunOffset;
    setLoadingMoreRuns(true);
    setMoreRunsError(null);
    try {
      const rows = await client.request<AgentRunSummary[]>(
        `/agent/runs?limit=${RUN_PAGE_SIZE}&offset=${offset}`,
      );
      setRuns((current) => {
        const known = new Set(current.map((run) => run.id));
        return [...current, ...rows.filter((run) => !known.has(run.id))];
      });
      setNextRunOffset(rows.length === RUN_PAGE_SIZE ? offset + rows.length : null);
    } catch (cause) {
      setMoreRunsError(cause instanceof Error ? cause.message : String(cause));
    } finally {
      setLoadingMoreRuns(false);
    }
  }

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
      detail: `${run.agent_name?.trim() || run.agent_id?.trim() || "未提供"} · ${run.step_count} 步`, at: run.created_at,
      runId: run.id, approval: false,
    })),
  ].filter((item) => filter === "all" || item.kind === filter)
    .sort((a, b) => new Date(b.at).getTime() - new Date(a.at).getTime());
  const paged = useLocalPagination(items, 20);

  useEffect(() => {
    paged.reset();
  }, [filter, paged.reset]);

  return <section className="view active" data-panel="activity" aria-busy={loading}>
    <PageHead
      title="活动"
      description="聚合需要你处理的审批、待确认、失败与最近的 Agent 运行。"
      actions={<>
        <button className="btn" type="button" onClick={() => void load()}>刷新</button>
      </>}
    />
    {error && <ErrorState title="活动加载失败" message={error} retry={() => void load()} />}
    <Tabs
      items={[
        { id: "all", label: "全部" },
        { id: "approval", label: "审批" },
        { id: "question", label: "待确认" },
        { id: "failure", label: "失败" },
        { id: "run", label: "运行" },
      ]}
      active={filter}
      onSelect={(id) => setFilter(id as typeof filter)}
      ariaLabel="活动筛选"
    />
    <div className="note"><strong>当前可用范围</strong><p>活动流聚合「需要你」与最近 Agent 运行；文档、成员和系统配置变更事件尚未进入此视图。</p></div>
    <section className="panel"><div className="panel-head"><h2>时间线</h2><span className="more">{items.length}</span></div>
      <DataTable
        columns={[
          { key: "at", header: "时间", width: 120, render: (item) => fmtTime(item.at) },
          { key: "kind", header: "类型", width: 80, render: (item) => <span className="chip">{KIND_LABEL[item.kind] ?? item.kind}</span> },
          {
            key: "title",
            header: "内容",
            render: (item) => (
              <>
                <div className="task-name">{item.title}</div>
                <div className="task-sub">{item.detail}</div>
              </>
            ),
          },
        ]}
        rows={paged.rows}
        rowKey={(item) => item.id}
        loading={loading && items.length === 0}
        loadingLabel="正在加载活动"
        fixedLayout
        onRowClick={(item) => navigate(item.approval ? "inbox" : "task-detail", item.runId)}
        empty={<EmptyState title="暂无活动" description="运行任务或产生审批后会出现在这里" />}
        pagination={paged.pagination}
      />
      {(filter === "all" || filter === "run") && (nextRunOffset !== null || moreRunsError) ? (
        <div className="task-load-more">
          {nextRunOffset !== null ? (
            <button className="btn sm" type="button" disabled={loadingMoreRuns} onClick={() => void loadMoreRuns()}>
              {loadingMoreRuns ? "正在加载更多运行…" : "加载更多运行"}
            </button>
          ) : null}
          {moreRunsError ? <span className="task-load-more-error" role="alert">加载更多运行失败：{moreRunsError}</span> : null}
        </div>
      ) : null}
    </section>
  </section>;
}
