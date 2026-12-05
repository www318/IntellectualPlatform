/**
 * Agent Command Center：多 Agent 任务编排的统一入口。
 *
 * 四个区域分责明确，不要让它们抢同一块注意力：
 *   左  任务导航      —— 看有哪些任务树
 *   中  任务拓扑画布   —— 看谁在做什么、谁产出了谁（视觉中心）
 *   右  Agent 详情    —— 看单个 Agent 的状态、沙箱与结果
 *   下  执行时间线    —— 看过程、并行泳道、错误
 *
 * 数据流单向：api 层取数 → 本页 store → 各面板订阅。不让每个面板自己拉一份，
 * 否则画布显示执行中、右侧显示已完成这类不一致迟早出现。
 *
 * 事件靠 `GET /api/runs/{id}/events` 的 sequence 增量续订，而不是只信 SSE 的
 * 到达顺序：重连时按 lastSequence 补拉，事件不会重复渲染也不会漏。
 */

import { useCallback, useEffect, useMemo, useState } from "react";

import { Button, EmptyState, ErrorState, LoadingState, PageHead } from "../ui";
import { fmtDuration, statusMeta, toast } from "../../ui";
import { CONNECTION_META } from "../realtime/labels";
import { useRealtimeEvents } from "../realtime/useRealtimeEvents";
import { useNavigate } from "../router";
import { AgentInspector } from "./agent-command-center/AgentInspector";
import { AgentTreeCanvas } from "./agent-command-center/AgentTreeCanvas";
import { ExecutionTimeline } from "./agent-command-center/ExecutionTimeline";
import {
  fetchActiveRootRuns,
  fetchRunTree,
  openTimelineStream,
  recoverTimeline,
  timelineKey,
} from "./agent-command-center/api";
import type { AgentNode, TimelineEntry } from "./agent-command-center/types";

const REFRESH_MS = 5_000;

export function AgentCommandCenterPage() {
  const navigate = useNavigate();
  const [roots, setRoots] = useState<AgentNode[]>([]);
  const [activeRootId, setActiveRootId] = useState<string | null>(null);
  const [runs, setRuns] = useState<AgentNode[]>([]);
  const [selectedRunId, setSelectedRunId] = useState<string | null>(null);
  const [filter, setFilter] = useState<"all" | "errors" | "tools">("all");
  const [loading, setLoading] = useState(true);
  const [treeLoading, setTreeLoading] = useState(false);
  const [listError, setListError] = useState<string | null>(null);
  const [treeError, setTreeError] = useState<string | null>(null);

  // 根运行事件走 SSE；树仍按固定间隔刷新，因为子运行的状态变化不一定有事件。
  const rootId = activeRootId;
  const stream = useRealtimeEvents<TimelineEntry>(
    rootId
      ? {
          key: rootId,
          open: (after, signal) => openTimelineStream(rootId, after, signal),
          interpret: (entry, cursor) => ({ item: entry, cursor: Math.max(cursor, entry.sequence) }),
          keyOf: timelineKey,
          recover: (after, signal) => recoverTimeline(rootId, after, signal),
        }
      : null,
  );
  const entries = stream.items;

  const selectedNode = useMemo(
    () => runs.find((run) => run.run_id === selectedRunId) ?? null,
    [runs, selectedRunId],
  );

  const loadTree = useCallback(async (runId: string, silent = false) => {
    if (!silent) setTreeLoading(true);
    try {
      const tree = await fetchRunTree(runId);
      const nextRuns = tree.runs ?? [];
      setRuns(nextRuns);
      setSelectedRunId((current) => {
        if (current && nextRuns.some((run) => run.run_id === current)) return current;
        return tree.root_run_id ?? nextRuns[0]?.run_id ?? null;
      });
      setTreeError(null);
    } catch (cause) {
      if (!silent) {
        setTreeError(cause instanceof Error ? cause.message : "加载任务图失败");
      }
    } finally {
      if (!silent) setTreeLoading(false);
    }
  }, []);

  const loadRoots = useCallback(async () => {
    setLoading(true);
    setListError(null);
    try {
      const list = await fetchActiveRootRuns(20);
      setRoots(list);
      const first = list[0];
      if (!first) {
        setActiveRootId(null);
        setRuns([]);
        setSelectedRunId(null);
        setTreeError(null);
        return;
      }
      setActiveRootId(first.run_id);
      setSelectedRunId(first.run_id);
      await loadTree(first.run_id);
    } catch (cause) {
      setListError(cause instanceof Error ? cause.message : "加载任务列表失败");
      toast("加载任务列表失败", "error");
    } finally {
      setLoading(false);
    }
  }, [loadTree]);

  useEffect(() => {
    void loadRoots();
  }, [loadRoots]);

  // 子运行的状态变化不一定产生根事件，任务树继续按固定间隔刷新。
  useEffect(() => {
    if (!activeRootId) return undefined;
    const timer = window.setInterval(() => {
      void loadTree(activeRootId, true);
    }, REFRESH_MS);
    return () => window.clearInterval(timer);
  }, [activeRootId, loadTree]);

  const handleSelectRoot = useCallback(
    async (runId: string) => {
      setActiveRootId(runId);
      setSelectedRunId(runId);
      setTreeError(null);
      await loadTree(runId);
    },
    [loadTree],
  );

  const handleOpenRun = useCallback(
    (runId: string) => {
      navigate("task-detail", runId);
    },
    [navigate],
  );

  const runningCount = runs.filter((run) => run.status === "running" || run.status === "in_progress").length;
  const doneCount = runs.filter((run) => run.status === "completed" || run.status === "succeeded").length;
  const failedCount = runs.filter((run) => run.status === "failed").length;
  const conn = CONNECTION_META[stream.connection];

  return (
    <section className="view active acc-root">
      <PageHead
        title="Agent 指挥中心"
        description="多 Agent 任务编排、执行追踪与结果交付"
        meta={
          <>
            <span className={`chip ${conn.tone}`} role="status" aria-live="polite">
              {conn.label}
            </span>
            {activeRootId ? <span className="acc-root-id">任务 {activeRootId.slice(0, 8)}</span> : null}
          </>
        }
        actions={
          <div className="acc-header-stats">
            <span className="chip brand">运行中 {runningCount}</span>
            <span className="chip ok">完成 {doneCount}</span>
            <span className="chip danger">失败 {failedCount}</span>
          </div>
        }
      />

      <div className="acc-body">
        <nav className="acc-nav" aria-label="多 Agent 任务">
          <header className="acc-nav-head">
            <strong>任务</strong>
            <span className="acc-nav-count">{roots.length}</span>
          </header>
          {loading && !roots.length ? <LoadingState rows={3} label="正在读取任务列表" /> : null}
          {listError ? (
            <ErrorState
              title="无法读取任务列表"
              message={listError}
              retry={() => void loadRoots()}
            />
          ) : null}
          {!loading && !listError && !roots.length ? (
            <EmptyState
              title="还没有多 Agent 任务"
              description="在会话里让 Agent 使用委派工具，或从运行列表打开一个父子运行。"
              action={<Button size="sm" onClick={() => navigate("tasks")}>打开任务中心</Button>}
            />
          ) : null}
          <ul className="acc-nav-list">
            {roots.map((root) => (
              <li key={root.run_id}>
                <button
                  type="button"
                  className={root.run_id === activeRootId ? "acc-nav-item active" : "acc-nav-item"}
                  aria-current={root.run_id === activeRootId ? "true" : undefined}
                  onClick={() => void handleSelectRoot(root.run_id)}
                >
                  <span className="acc-nav-title">{truncate(root.question, 34)}</span>
                  <span className="acc-nav-meta">
                    {fmtDuration(root.created_at, root.updated_at)} · {statusMeta(root.status).label}
                  </span>
                </button>
              </li>
            ))}
          </ul>
        </nav>

        <main className="acc-main">
          <AgentTreeCanvas
            runs={runs}
            selectedRunId={selectedRunId}
            loading={treeLoading}
            error={treeError}
            onSelect={setSelectedRunId}
            onOpen={handleOpenRun}
            onRetry={() => (activeRootId ? void loadTree(activeRootId) : undefined)}
            onOpenTasks={() => navigate("tasks")}
          />
          <ExecutionTimeline
            entries={entries}
            runs={runs}
            filter={filter}
            onFilterChange={setFilter}
            onJumpToRun={setSelectedRunId}
          />
        </main>

        <AgentInspector
          node={selectedNode}
          rootRunId={activeRootId}
          entries={entries}
          onOpenRun={handleOpenRun}
        />
      </div>
    </section>
  );
}

function truncate(value: string | null, max: number): string {
  const text = (value ?? "").replace(/\s+/g, " ").trim();
  if (!text) return "未命名任务";
  return text.length > max ? `${text.slice(0, max)}…` : text;
}
