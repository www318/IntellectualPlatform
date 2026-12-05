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
 * 到达顺序：重连时按 lastSequence 补拉，事件不会重复渲染也不会漏。根运行由本页
 * 订阅，仍在执行的子 Agent 各自订阅一条，时间线再按真实时间合并。
 */

import {
  useCallback,
  useEffect,
  useMemo,
  useRef,
  useState,
  type CSSProperties,
  type PointerEvent as ReactPointerEvent,
} from "react";

import { Button, EmptyState, ErrorState, LoadingState, PageHead } from "../ui";
import { fmtDuration, statusMeta, toast } from "../../ui";
import { CONNECTION_META } from "../realtime/labels";
import type { RealtimeConnection } from "../realtime/realtime";
import { useRealtimeEvents } from "../realtime/useRealtimeEvents";
import { useNavigate, useRoute } from "../router";
import { AgentInspector } from "./agent-command-center/AgentInspector";
import { AgentTreeCanvas } from "./agent-command-center/AgentTreeCanvas";
import { ExecutionTimeline } from "./agent-command-center/ExecutionTimeline";
import {
  fetchActiveRootRuns,
  fetchRunTree,
  mergeTimelineEntries,
  openTimelineStream,
  recoverTimeline,
  timelineKey,
} from "./agent-command-center/api";
import {
  DEFAULT_CENTER_LAYOUT,
  DEFAULT_INSPECTOR_WIDTH,
  DEFAULT_NAV_WIDTH,
  clampInspectorWidth,
  clampNavWidth,
  readCenterLayout,
  writeCenterLayout,
  type CenterLayoutPrefs,
} from "./agent-command-center/panel-prefs";
import type { AgentNode, TimelineEntry, TimelineScope } from "./agent-command-center/types";

const REFRESH_MS = 5_000;
const MAX_CHILD_STREAMS = 8;

interface ChildStream {
  items: TimelineEntry[];
  connection: RealtimeConnection;
  error: string;
}

export function AgentCommandCenterPage() {
  const navigate = useNavigate();
  const { id: initialRunId } = useRoute();
  const [roots, setRoots] = useState<AgentNode[]>([]);
  const [activeRootId, setActiveRootId] = useState<string | null>(null);
  const [runs, setRuns] = useState<AgentNode[]>([]);
  const [selectedRunId, setSelectedRunId] = useState<string | null>(null);
  const [filter, setFilter] = useState<"all" | "errors" | "tools">("all");
  const [scope, setScope] = useState<TimelineScope>("all");
  const [loading, setLoading] = useState(true);
  const [treeLoading, setTreeLoading] = useState(false);
  const [listError, setListError] = useState<string | null>(null);
  const [treeError, setTreeError] = useState<string | null>(null);
  const [childStreams, setChildStreams] = useState<Record<string, ChildStream>>({});
  const [liveRunId, setLiveRunId] = useState<string | null>(null);
  const [prefs, setPrefs] = useState<CenterLayoutPrefs>(() => readCenterLayout());
  /** 只接受最新一次树请求的结果，避免快速切换根运行时旧响应回写。 */
  const treeRequestRef = useRef(0);

  useEffect(() => {
    writeCenterLayout(prefs);
  }, [prefs]);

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

  // 选中的 Agent 优先订阅；其余子运行也各占一条，直到上限。已完成的子运行
  // 同样订阅，否则它的事件会在完成的瞬间从「全部 Agent」时间线里消失。
  const streamRunIds = useMemo(() => {
    const ids: string[] = [];
    const push = (runId: string | null) => {
      if (!runId || runId === activeRootId || ids.includes(runId)) return;
      if (!runs.some((run) => run.run_id === runId)) return;
      ids.push(runId);
    };
    push(selectedRunId);
    for (const run of runs) {
      if (run.run_id !== activeRootId) push(run.run_id);
    }
    return ids.slice(0, MAX_CHILD_STREAMS);
  }, [activeRootId, runs, selectedRunId]);

  const handleChildUpdate = useCallback(
    (
      runId: string,
      items: TimelineEntry[],
      connection: RealtimeConnection,
      error: string,
    ) => {
      setChildStreams((previous) => {
        const current = previous[runId];
        if (
          current &&
          current.items === items &&
          current.connection === connection &&
          current.error === error
        ) {
          return previous;
        }
        return { ...previous, [runId]: { items, connection, error } };
      });
    },
    [],
  );

  const timelineEntries = useMemo(() => {
    const known = new Set(runs.map((run) => run.run_id));
    if (activeRootId) known.add(activeRootId);
    // 合并所有已收到事件的子流，而不只是“当前仍在订阅”的那几条：子运行完成
    // 后事件不能消失；切换根运行时旧子流由 known 过滤掉。
    return mergeTimelineEntries(
      [entries, ...Object.values(childStreams).map((child) => child.items)],
      (runId) => known.has(runId),
    );
  }, [entries, childStreams, runs, activeRootId]);

  const latestEntry = timelineEntries[timelineEntries.length - 1];
  const latestKey = latestEntry ? timelineKey(latestEntry) : "";
  const latestRunId = latestEntry?.run_id ?? null;

  // 新事件到达时短暂高亮对应节点；是否保持选中由用户决定，事件不能抢走选择。
  useEffect(() => {
    if (!latestKey || !latestRunId) return undefined;
    setLiveRunId(latestRunId);
    const timer = window.setTimeout(() => setLiveRunId(null), 1_600);
    return () => window.clearTimeout(timer);
  }, [latestKey, latestRunId]);

  const loadTree = useCallback(async (runId: string, silent = false) => {
    // 快速切换根运行时，较慢的旧响应不能覆盖新树。
    const request = ++treeRequestRef.current;
    if (!silent) setTreeLoading(true);
    try {
      const tree = await fetchRunTree(runId);
      if (request !== treeRequestRef.current) return;
      const nextRuns = tree.runs ?? [];
      setRuns(nextRuns);
      setSelectedRunId((current) => {
        if (current && nextRuns.some((run) => run.run_id === current)) return current;
        return tree.root_run_id ?? nextRuns[0]?.run_id ?? null;
      });
      setTreeError(null);
    } catch (cause) {
      if (request !== treeRequestRef.current) return;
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
      const first = list.find((run) => run.run_id === initialRunId) ?? list[0];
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
  }, [loadTree, initialRunId]);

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
      if (runId === activeRootId) return;
      setActiveRootId(runId);
      setSelectedRunId(null);
      // 旧树与旧子流立即清空，避免切换瞬间用新任务名显示上一棵树。
      setRuns([]);
      setChildStreams({});
      setTreeError(null);
      await loadTree(runId);
    },
    [activeRootId, loadTree],
  );

  const handleOpenRun = useCallback(
    (runId: string) => {
      navigate("task-detail", runId);
    },
    [navigate],
  );

  const handleOpenTrace = useCallback(
    (runId: string) => {
      navigate("agent-timeline", runId);
    },
    [navigate],
  );

  const beginResize = useCallback(
    (kind: "nav" | "inspector", event: ReactPointerEvent<HTMLButtonElement>) => {
      event.preventDefault();
      const startX = event.clientX;
      const startWidth = kind === "nav" ? prefs.navWidth : prefs.inspectorWidth;
      document.body.classList.add("layout-resizing");
      const onMove = (move: PointerEvent) => {
        const delta = move.clientX - startX;
        setPrefs((current) => ({
          ...current,
          ...(kind === "nav"
            ? { navWidth: clampNavWidth(startWidth + delta) }
            : { inspectorWidth: clampInspectorWidth(startWidth - delta) }),
        }));
      };
      const onUp = () => {
        document.body.classList.remove("layout-resizing");
        window.removeEventListener("pointermove", onMove);
        window.removeEventListener("pointerup", onUp);
      };
      window.addEventListener("pointermove", onMove);
      window.addEventListener("pointerup", onUp);
    },
    [prefs.inspectorWidth, prefs.navWidth],
  );

  const resetLayout = useCallback(() => {
    setPrefs({ ...DEFAULT_CENTER_LAYOUT });
  }, []);

  // 默认宽度交给 CSS，让 1280px 以下的媒体查询继续生效；只有用户拖拽过
  // 或折叠时才写内联变量。
  const bodyStyle = {
    ...(prefs.navCollapsed
      ? { "--acc-nav-width": "0px", "--acc-nav-gap": "0px" }
      : prefs.navWidth !== DEFAULT_NAV_WIDTH
        ? { "--acc-nav-width": `${prefs.navWidth}px` }
        : {}),
    ...(prefs.inspectorCollapsed
      ? { "--acc-inspector-width": "0px", "--acc-inspector-gap": "0px" }
      : prefs.inspectorWidth !== DEFAULT_INSPECTOR_WIDTH
        ? { "--acc-inspector-width": `${prefs.inspectorWidth}px` }
        : {}),
  } as CSSProperties;

  const runningCount = runs.filter((run) => run.status === "running" || run.status === "in_progress").length;
  const doneCount = runs.filter((run) => run.status === "completed" || run.status === "succeeded").length;
  const failedCount = runs.filter((run) => run.status === "failed").length;
  const conn = CONNECTION_META[stream.connection];
  const childError = streamRunIds
    .map((runId) => childStreams[runId]?.error)
    .find((error) => Boolean(error));
  const selectedChildStream =
    selectedRunId && selectedRunId !== activeRootId ? childStreams[selectedRunId] : undefined;
  const selectedConnection =
    selectedRunId && selectedRunId !== activeRootId
      ? selectedChildStream?.connection ?? "connecting"
      : stream.connection;
  const selectedStreamError = selectedChildStream?.error || stream.error || null;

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
          <div className="acc-header-actions">
            <div className="acc-header-stats">
              <span className="chip brand">运行中 {runningCount}</span>
              <span className="chip ok">完成 {doneCount}</span>
              <span className="chip danger">失败 {failedCount}</span>
            </div>
            <div className="acc-layout-actions" role="group" aria-label="布局控制">
              <Button
                size="sm"
                variant="secondary"
                aria-pressed={!prefs.navCollapsed}
                onClick={() => setPrefs((current) => ({ ...current, navCollapsed: !current.navCollapsed }))}
              >
                {prefs.navCollapsed ? "显示任务导航" : "收起任务导航"}
              </Button>
              <Button
                size="sm"
                variant="secondary"
                aria-pressed={!prefs.inspectorCollapsed}
                onClick={() =>
                  setPrefs((current) => ({ ...current, inspectorCollapsed: !current.inspectorCollapsed }))
                }
              >
                {prefs.inspectorCollapsed ? "显示 Agent 详情" : "收起 Agent 详情"}
              </Button>
              <Button size="sm" variant="secondary" onClick={resetLayout}>
                重置布局
              </Button>
            </div>
          </div>
        }
      />

      <div
        className={`acc-body${prefs.navCollapsed ? " nav-collapsed" : ""}${
          prefs.inspectorCollapsed ? " inspector-collapsed" : ""
        }`}
        style={bodyStyle}
      >
        {!prefs.navCollapsed ? (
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
        ) : null}

        {!prefs.navCollapsed ? (
          <button
            type="button"
            className="acc-resizer"
            data-acc-resize="nav"
            aria-label="调整任务导航宽度"
            title="拖动调整任务导航宽度"
            onPointerDown={(event) => beginResize("nav", event)}
          />
        ) : null}

        <main className="acc-main">
          <AgentTreeCanvas
            runs={runs}
            selectedRunId={selectedRunId}
            liveRunId={liveRunId}
            loading={treeLoading}
            error={treeError}
            onSelect={setSelectedRunId}
            onOpen={handleOpenRun}
            onRetry={() => (activeRootId ? void loadTree(activeRootId) : undefined)}
            onOpenTasks={() => navigate("tasks")}
          />
          <ExecutionTimeline
            entries={timelineEntries}
            runs={runs}
            filter={filter}
            onFilterChange={setFilter}
            onJumpToRun={setSelectedRunId}
            scope={scope}
            onScopeChange={setScope}
            selectedRunId={selectedRunId}
            connection={stream.connection}
            error={stream.error || childError || null}
          />
        </main>

        {!prefs.inspectorCollapsed ? (
          <button
            type="button"
            className="acc-resizer"
            data-acc-resize="inspector"
            aria-label="调整 Agent 详情宽度"
            title="拖动调整 Agent 详情宽度"
            onPointerDown={(event) => beginResize("inspector", event)}
          />
        ) : null}

        {!prefs.inspectorCollapsed ? (
          <AgentInspector
            node={selectedNode}
            rootRunId={activeRootId}
            entries={timelineEntries}
            connection={selectedConnection}
            streamError={selectedStreamError}
            onOpenRun={handleOpenRun}
            onOpenTrace={handleOpenTrace}
          />
        ) : null}
      </div>

      {streamRunIds.map((runId) => (
        <RunEventCollector key={runId} runId={runId} onUpdate={handleChildUpdate} />
      ))}
    </section>
  );
}

/**
 * 单个子 Agent 的事件订阅器。
 *
 * 没有 UI：它只是把 `useRealtimeEvents` 的结果交给页面统一合并。用组件而不是
 * 在页面里循环调用 Hook，才能保证每个子运行拥有独立、可正确清理的连接。
 */
function RunEventCollector({
  runId,
  onUpdate,
}: {
  runId: string;
  onUpdate: (
    runId: string,
    items: TimelineEntry[],
    connection: RealtimeConnection,
    error: string,
  ) => void;
}) {
  const stream = useRealtimeEvents<TimelineEntry>({
    key: runId,
    open: (after, signal) => openTimelineStream(runId, after, signal),
    interpret: (entry, cursor) => ({ item: entry, cursor: Math.max(cursor, entry.sequence) }),
    keyOf: timelineKey,
    recover: (after, signal) => recoverTimeline(runId, after, signal),
  });

  useEffect(() => {
    onUpdate(runId, stream.items, stream.connection, stream.error);
  }, [runId, stream.items, stream.connection, stream.error, onUpdate]);

  return null;
}

function truncate(value: string | null, max: number): string {
  const text = (value ?? "").replace(/\s+/g, " ").trim();
  if (!text) return "未命名任务";
  return text.length > max ? `${text.slice(0, max)}…` : text;
}
