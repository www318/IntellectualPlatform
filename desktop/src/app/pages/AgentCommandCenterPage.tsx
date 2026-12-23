/**
 * Agent Command Center：多 Agent 任务编排的统一入口。
 *
 * 五个区域分责明确，不要让它们抢同一块注意力：
 *   顶  Run Context Bar —— 当前任务、真实计数与动作
 *   左  任务导航        —— Team Run / 任务 / 执行节点
 *   中  任务拓扑画布     —— 看谁在做什么、谁产出了谁（视觉中心）
 *   右  Agent Inspector —— 看单个 Agent 的状态、上下文与结果
 *   下  执行时间线      —— 看并行泳道、工具调用与错误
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

import { Button, EmptyState, ErrorState, LoadingState, Popover } from "../ui";
import { fmtDuration, runStatusMeta, statusMeta, toast } from "../../ui";
import type { TeamBoard } from "../../types";
import { CONNECTION_META } from "../realtime/labels";
import type { RealtimeConnection } from "../realtime/realtime";
import { useRealtimeEvents } from "../realtime/useRealtimeEvents";
import { useNavigate, useRoute } from "../router";
import { AgentInspector } from "./agent-command-center/AgentInspector";
import { AgentTreeCanvas } from "./agent-command-center/AgentTreeCanvas";
import { ExecutionTimeline } from "./agent-command-center/ExecutionTimeline";
import {
  cancelAgentRun,
  cancelTeamRun,
  fetchActiveRootRuns,
  fetchRunTree,
  fetchTeamBoardForSupervisor,
  mergeTimelineEntries,
  openTimelineStream,
  recoverTimeline,
  timelineKey,
} from "./agent-command-center/api";
import {
  DEFAULT_CENTER_LAYOUT,
  DEFAULT_INSPECTOR_WIDTH,
  DEFAULT_NAV_WIDTH,
  DEFAULT_TIMELINE_HEIGHT,
  clampInspectorWidth,
  clampNavWidth,
  clampTimelineHeight,
  readCenterLayout,
  writeCenterLayout,
  type CenterLayoutPrefs,
} from "./agent-command-center/panel-prefs";
import type { AgentNode, TimelineEntry, TimelineScope } from "./agent-command-center/types";

const REFRESH_MS = 5_000;
const MAX_CHILD_STREAMS = 8;
const ROOT_PAGE_SIZE = 20;
const ROOT_SERVER_PAGE_SIZE = 100;

function appendUniqueRoots(current: AgentNode[], page: AgentNode[]): AgentNode[] {
  const known = new Set(current.map((run) => run.run_id));
  return [...current, ...page.filter((run) => !known.has(run.run_id))];
}

interface ChildStream {
  items: TimelineEntry[];
  connection: RealtimeConnection;
  error: string;
}

/**
 * 深链接可能指向不在最近列表里的 Team Run，或传进了一个委派子运行。
 * 用运行树找到它真正归属的根节点，不能静默落回最新一条完全不同的运行。
 */
async function resolveLinkedRoot(initialRunId: string): Promise<AgentNode | null> {
  let tree = await fetchRunTree(initialRunId);
  const linked = tree.runs.find((run) => run.run_id === initialRunId) ?? tree.runs[0];
  const lineageRoot = linked?.root_run_id;
  if (lineageRoot && lineageRoot !== tree.root_run_id) {
    tree = await fetchRunTree(lineageRoot);
  }
  return (
    tree.runs.find((run) => run.run_id === tree.root_run_id) ??
    tree.runs.find((run) => !run.parent_run_id) ??
    tree.runs[0] ??
    null
  );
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
  const [childReconnectToken, setChildReconnectToken] = useState(0);
  const [liveRunId, setLiveRunId] = useState<string | null>(null);
  const [query, setQuery] = useState("");
  const [searchRoots, setSearchRoots] = useState<AgentNode[] | null>(null);
  const [searchResultText, setSearchResultText] = useState("");
  const [searching, setSearching] = useState(false);
  const [searchError, setSearchError] = useState<string | null>(null);
  const [searchNonce, setSearchNonce] = useState(0);
  const [rootLimit, setRootLimit] = useState(ROOT_PAGE_SIZE);
  const [rootsCursor, setRootsCursor] = useState(0);
  const [searchCursor, setSearchCursor] = useState(0);
  const [rootsHasMore, setRootsHasMore] = useState(false);
  const [searchHasMore, setSearchHasMore] = useState(false);
  const [loadingMoreRoots, setLoadingMoreRoots] = useState(false);
  const [moreRootsError, setMoreRootsError] = useState<string | null>(null);
  const [focusMode, setFocusMode] = useState(false);
  const [teamBoard, setTeamBoard] = useState<TeamBoard | null>(null);
  const [layoutMenuAnchor, setLayoutMenuAnchor] = useState<HTMLElement | null>(null);
  const [prefs, setPrefs] = useState<CenterLayoutPrefs>(() => readCenterLayout());
  /** 只接受最新一次树请求的结果，避免快速切换根运行时旧响应回写。 */
  const treeRequestRef = useRef(0);
  /** 同上：Team Run 看板也必须只接受当前根运行的结果。 */
  const teamRequestRef = useRef(0);
  /** 只接受最新一次历史任务搜索的结果，避免慢响应覆盖新关键词。 */
  const searchRequestRef = useRef(0);
  /** 换关键词/重新载入列表后，旧的分页响应不能再追加到新列表。 */
  const moreRootsRequestRef = useRef(0);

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
  const activeRoot = useMemo(
    () =>
      runs.find((run) => run.run_id === activeRootId) ??
      roots.find((run) => run.run_id === activeRootId) ??
      null,
    [activeRootId, roots, runs],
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

  /**
   * 手动重新读取本页订阅的所有事件流。
   *
   * 根流由本组件持有；每个子流各自在 RunEventCollector 内订阅。用同一个
   * token 通知所有在挂载的收集器，避免只重连根流却留下已经失败的子运行。
   */
  const reconnectStreams = useCallback(() => {
    stream.reconnect();
    setChildReconnectToken((value) => value + 1);
  }, [stream.reconnect]);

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
      // 5 秒刷新时只有真正变化的运行才换对象，画布布局与 memo 才能复用。
      setRuns((previous) => mergeRuns(previous, nextRuns));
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

  /**
   * 根运行对应的 Team Run 看板。
   *
   * 这是可选增强：没有关联 Team Run（或旧服务端不支持精确查询）时保持 null，
   * 页面用真实运行数据照常工作，不把别的团队看板套在当前任务上。
   */
  const loadTeam = useCallback(async (runId: string) => {
    const request = ++teamRequestRef.current;
    try {
      const board = await fetchTeamBoardForSupervisor(runId);
      if (request !== teamRequestRef.current) return;
      setTeamBoard(board);
    } catch {
      // Team Run 是可选增强：轮询失败时保留上一份同一根运行的真实看板，
      // 避免任务与 Worktree 在瞬时网络抖动中消失；切换根运行时已主动清空。
      if (request !== teamRequestRef.current) return;
    }
  }, []);

  const loadRoots = useCallback(async () => {
    setLoading(true);
    setListError(null);
    moreRootsRequestRef.current += 1;
    setRootsHasMore(false);
    setSearchHasMore(false);
    setRootsCursor(0);
    setSearchCursor(0);
    setLoadingMoreRoots(false);
    setMoreRootsError(null);
    try {
      const list = await fetchActiveRootRuns(ROOT_SERVER_PAGE_SIZE);
      let linkedRoot: AgentNode | null = null;
      if (initialRunId && !list.some((run) => run.run_id === initialRunId)) {
        try {
          linkedRoot = await resolveLinkedRoot(initialRunId);
        } catch (cause) {
          throw new Error(
            `无法打开指定运行：${cause instanceof Error ? cause.message : String(cause)}`,
          );
        }
        if (!linkedRoot) throw new Error("无法打开指定运行：运行树为空");
      }
      let nextRoots = list;
      if (linkedRoot) {
        const linkedId = linkedRoot.run_id;
        nextRoots = [linkedRoot, ...list.filter((run) => run.run_id !== linkedId)];
      }
      setRoots(nextRoots);
      setRootsCursor(list.length);
      setRootsHasMore(list.length >= ROOT_SERVER_PAGE_SIZE);
      const first = linkedRoot ?? nextRoots.find((run) => run.run_id === initialRunId) ?? nextRoots[0];
      if (!first) {
        setActiveRootId(null);
        setRuns([]);
        setSelectedRunId(null);
        setTeamBoard(null);
        setTreeError(null);
        return;
      }
      setActiveRootId(first.run_id);
      setSelectedRunId(first.run_id);
      await loadTree(first.run_id);
      void loadTeam(first.run_id);
    } catch (cause) {
      setListError(cause instanceof Error ? cause.message : "加载任务列表失败");
      toast("加载任务列表失败", "error");
    } finally {
      setLoading(false);
    }
  }, [loadTeam, loadTree, initialRunId]);

  useEffect(() => {
    void loadRoots();
  }, [loadRoots]);

  const searchText = query.trim();
  const searchResultReady = Boolean(searchText) && searchResultText === searchText;
  const visibleRoots = searchText ? (searchResultReady ? (searchRoots ?? []) : []) : roots;
  const displayedRoots = visibleRoots.slice(0, rootLimit);
  const searchBusy =
    Boolean(searchText) &&
    !searchError &&
    (searching || searchRoots === null || !searchResultReady);

  useEffect(() => {
    setRootLimit(ROOT_PAGE_SIZE);
    moreRootsRequestRef.current += 1;
    setLoadingMoreRoots(false);
    setMoreRootsError(null);
    setSearchHasMore(false);
    setSearchCursor(0);
    if (!searchText) {
      searchRequestRef.current += 1;
      setSearchRoots(null);
      setSearchResultText("");
      setSearching(false);
      setSearchError(null);
      return undefined;
    }
    const request = ++searchRequestRef.current;
    setSearching(true);
    setSearchError(null);
    setSearchRoots(null);
    const timer = window.setTimeout(() => {
      void fetchActiveRootRuns(ROOT_SERVER_PAGE_SIZE, searchText)
        .then((list) => {
          if (request !== searchRequestRef.current) return;
          setSearchRoots(list);
          setSearchCursor(list.length);
          setSearchHasMore(list.length >= ROOT_SERVER_PAGE_SIZE);
          setSearchResultText(searchText);
          setSearching(false);
        })
        .catch((cause) => {
          if (request !== searchRequestRef.current) return;
          setSearchError(cause instanceof Error ? cause.message : "搜索任务失败");
          setSearching(false);
        });
    }, 250);
    return () => window.clearTimeout(timer);
  }, [searchNonce, searchText]);

  const loadMoreRoots = useCallback(async () => {
    const usingSearch = Boolean(searchText);
    if (loadingMoreRoots || !(usingSearch ? searchHasMore : rootsHasMore)) return;
    const request = ++moreRootsRequestRef.current;
    const offset = usingSearch ? searchCursor : rootsCursor;
    setLoadingMoreRoots(true);
    setMoreRootsError(null);
    try {
      const page = await fetchActiveRootRuns(
        ROOT_SERVER_PAGE_SIZE,
        usingSearch ? searchText : "",
        offset,
      );
      if (request !== moreRootsRequestRef.current) return;
      if (usingSearch) {
        setSearchRoots((current) => appendUniqueRoots(current ?? [], page));
        setSearchCursor(offset + page.length);
        setSearchHasMore(page.length >= ROOT_SERVER_PAGE_SIZE);
      } else {
        setRoots((current) => appendUniqueRoots(current, page));
        setRootsCursor(offset + page.length);
        setRootsHasMore(page.length >= ROOT_SERVER_PAGE_SIZE);
      }
      if (page.length) setRootLimit((limit) => limit + ROOT_PAGE_SIZE);
    } catch (cause) {
      if (request !== moreRootsRequestRef.current) return;
      setMoreRootsError(cause instanceof Error ? cause.message : "加载更多任务失败");
    } finally {
      if (request === moreRootsRequestRef.current) setLoadingMoreRoots(false);
    }
  }, [
    loadingMoreRoots,
    rootsCursor,
    rootsHasMore,
    searchCursor,
    searchHasMore,
    searchText,
  ]);

  // 子运行的状态变化不一定产生根事件，任务树与 Team Run 看板继续按固定间隔刷新。
  useEffect(() => {
    if (!activeRootId) return undefined;
    const timer = window.setInterval(() => {
      void loadTree(activeRootId, true);
      void loadTeam(activeRootId);
    }, REFRESH_MS);
    return () => window.clearInterval(timer);
  }, [activeRootId, loadTeam, loadTree]);

  const handleSelectRoot = useCallback(
    async (runId: string) => {
      if (runId === activeRootId) return;
      setActiveRootId(runId);
      setSelectedRunId(null);
      // 旧树、旧子流与旧 Team Run 立即清空，避免切换瞬间张冠李戴。
      setRuns([]);
      setChildStreams({});
      setTeamBoard(null);
      setTreeError(null);
      await loadTree(runId);
      void loadTeam(runId);
    },
    [activeRootId, loadTeam, loadTree],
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

  const handleCancel = useCallback(async () => {
    if (!activeRootId) return;
    const title = teamBoard?.run.objective || activeRoot?.question || activeRootId;
    if (!window.confirm(`确定取消「${title}」吗？`)) return;
    try {
      if (teamBoard) await cancelTeamRun(teamBoard.run.id);
      else await cancelAgentRun(activeRootId);
      toast("已提交取消请求", "ok");
      await loadTree(activeRootId);
      void loadTeam(activeRootId);
    } catch (cause) {
      toast(cause instanceof Error ? cause.message : "取消失败", "error");
    }
  }, [activeRoot, activeRootId, loadTeam, loadTree, teamBoard]);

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

  const beginTimelineResize = useCallback(
    (event: ReactPointerEvent<HTMLButtonElement>) => {
      event.preventDefault();
      const startY = event.clientY;
      const startHeight = prefs.timelineHeight;
      document.body.classList.add("layout-resizing");
      const onMove = (move: PointerEvent) => {
        setPrefs((current) => ({
          ...current,
          timelineHeight: clampTimelineHeight(startHeight - (move.clientY - startY)),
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
    [prefs.timelineHeight],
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
    ...(prefs.timelineHeight !== DEFAULT_TIMELINE_HEIGHT
      ? { "--acc-timeline-height": `${prefs.timelineHeight}px` }
      : {}),
  } as CSSProperties;

  const runningCount = runs.filter((run) => run.status === "running" || run.status === "in_progress").length;
  const doneCount = runs.filter((run) => run.status === "completed" || run.status === "succeeded").length;
  const partialCount = runs.filter(
    (run) =>
      run.status === "partial" ||
      run.status === "partially_succeeded" ||
      run.status === "partially_completed",
  ).length;
  const failedCount = runs.filter((run) => isFailedStatus(run.status)).length;
  const childConnections = streamRunIds.map((runId) => childStreams[runId]?.connection);
  const streamConnection: RealtimeConnection =
    stream.connection === "failed" || childConnections.includes("failed")
      ? "failed"
      : stream.connection === "reconnecting" ||
          stream.connection === "polling" ||
          childConnections.some((connection) => connection === "reconnecting" || connection === "polling")
        ? "reconnecting"
        : stream.connection;
  const conn = CONNECTION_META[streamConnection];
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

  const rootMeta = runStatusMeta((teamBoard?.run.status ?? activeRoot?.status ?? "queued").toLowerCase());
  const liveTokens = useMemo(() => {
    let total = 0;
    let reported = false;
    for (const entry of timelineEntries) {
      if (entry.type !== "execution.usage.reported") continue;
      total += Number(entry.raw.prompt_tokens ?? 0) + Number(entry.raw.completion_tokens ?? 0);
      reported = true;
    }
    return reported ? total : null;
  }, [timelineEntries]);
  const tokens = teamBoard ? teamBoard.run.total_tokens : liveTokens;
  const duration = activeRoot ? fmtDuration(activeRoot.created_at, activeRoot.updated_at) : "—";
  const title = teamBoard?.run.objective || activeRoot?.question || "未选择任务";
  const subtitle = activeRoot
    ? teamBoard
      ? `${teamBoard.run.team_name || "Agent Team"} · Team Run #${shortId(teamBoard.run.id)}`
      : `Agent Run #${shortId(activeRoot.run_id)} · ${activeRoot.agent_name || "多 Agent 任务"}`
    : "Agent Command Center";
  const activeStatus = (teamBoard?.run.status ?? activeRoot?.status ?? "").toLowerCase();
  const canCancel =
    Boolean(activeRootId) &&
    !["completed", "succeeded", "partial", "failed", "cancelled", "canceled"].includes(activeStatus);

  const childRuns = useMemo(
    () => runs.filter((run) => run.run_id !== activeRootId),
    [activeRootId, runs],
  );
  const filteredTasks = useMemo(() => {
    if (!teamBoard) return [];
    const text = query.trim().toLowerCase();
    return teamBoard.tasks.filter(
      (task) =>
        !text ||
        `${task.task_key} ${task.title} ${task.agent_name ?? ""}`.toLowerCase().includes(text),
    );
  }, [query, teamBoard]);
  const filteredChildren = useMemo(() => {
    const text = query.trim().toLowerCase();
    return text ? childRuns.filter((run) => matchesRun(run, text)) : childRuns;
  }, [childRuns, query]);

  return (
    <section className="view active acc-root">
      <h1 className="acc-sr-only">Agent 指挥中心</h1>

      <header className="acc-contextbar" aria-label="当前运行">
        <div className="acc-ctx-run">
          <strong title={title}>{title}</strong>
          <small>{subtitle}</small>
        </div>
        <span className={`chip ${rootMeta.tone}`}>{rootMeta.label}</span>

        <div className="acc-ctx-stats">
          <span className={`chip ${conn.tone}`} role="status" aria-live="polite">
            {conn.label}
          </span>
          <span className="chip brand">运行中 {runningCount}</span>
          <span className="chip ok">完成 {doneCount}</span>
          {partialCount > 0 ? <span className="chip warn">部分完成 {partialCount}</span> : null}
          <span className="chip danger">失败 {failedCount}</span>
          <span className="ctx-stat"><em>Agents</em><b>{runs.length}</b></span>
          <span className="ctx-stat">
            <em>Tokens</em>
            <b>{tokens == null ? "—" : tokens.toLocaleString("zh-CN")}</b>
          </span>
          <span className="ctx-stat"><em>Duration</em><b>{duration}</b></span>
        </div>

        <div className="acc-ctx-actions">
          <Button
            size="sm"
            variant="secondary"
            disabled={!activeRootId}
            onClick={() => activeRootId && handleOpenRun(activeRootId)}
          >
            打开 Run
          </Button>
          <Button
            size="sm"
            variant="danger"
            disabled={!canCancel}
            onClick={() => void handleCancel()}
          >
            取消运行
          </Button>
          <Button
            size="sm"
            variant="secondary"
            aria-haspopup="dialog"
            aria-expanded={layoutMenuAnchor !== null}
            onClick={(event) => setLayoutMenuAnchor(event.currentTarget)}
          >
            面板布局 <span aria-hidden="true">▾</span>
          </Button>
        </div>
      </header>

      <Popover
        open={layoutMenuAnchor !== null}
        anchor={layoutMenuAnchor}
        onClose={() => setLayoutMenuAnchor(null)}
        className="layout-menu"
      >
        <div className="layout-menu-head">面板布局</div>
        <button
          className="layout-menu-item"
          type="button"
          onClick={() => {
            setPrefs((current) => ({ ...current, navCollapsed: !current.navCollapsed }));
            setLayoutMenuAnchor(null);
          }}
        >
          {prefs.navCollapsed ? "显示任务导航" : "收起任务导航"}
          <small aria-hidden="true">{prefs.navCollapsed ? "当前隐藏" : "当前显示"}</small>
        </button>
        <button
          className="layout-menu-item"
          type="button"
          onClick={() => {
            setPrefs((current) => ({
              ...current,
              inspectorCollapsed: !current.inspectorCollapsed,
            }));
            setLayoutMenuAnchor(null);
          }}
        >
          {prefs.inspectorCollapsed ? "显示 Agent 详情" : "收起 Agent 详情"}
          <small aria-hidden="true">{prefs.inspectorCollapsed ? "当前隐藏" : "当前显示"}</small>
        </button>
        <div className="layout-menu-sep" />
        <button
          className="layout-menu-item"
          type="button"
          onClick={() => {
            resetLayout();
            setLayoutMenuAnchor(null);
          }}
        >
          重置布局
          <small aria-hidden="true">恢复默认宽度</small>
        </button>
      </Popover>

      <div
        className={`acc-body${prefs.navCollapsed ? " nav-collapsed" : ""}${
          prefs.inspectorCollapsed ? " inspector-collapsed" : ""
        }`}
        style={bodyStyle}
      >
        {!prefs.navCollapsed ? (
          <nav className="acc-nav" aria-label="多 Agent 任务">
            <header className="acc-nav-head">
              <strong>任务导航</strong>
              <span className="acc-nav-count">{visibleRoots.length}</span>
            </header>
            <label className="acc-nav-search">
              <span className="acc-sr-only">搜索任务或 Agent</span>
              <input
                type="search"
                value={query}
                placeholder="搜索任务或 Agent（含历史）"
                onChange={(event) => setQuery(event.target.value)}
              />
            </label>
            <div className="acc-nav-scroll" aria-busy={searchBusy ? "true" : undefined}>
              {loading && !roots.length ? <LoadingState rows={3} label="正在读取任务列表" /> : null}
              {!searchText && listError ? (
                <ErrorState
                  title="无法读取任务列表"
                  message={listError}
                  retry={() => void loadRoots()}
                />
              ) : null}
              {searchBusy ? (
                <p className="acc-nav-note" role="status">正在搜索历史运行…</p>
              ) : null}
              {searchError ? (
                <ErrorState
                  title="搜索任务失败"
                  message={searchError}
                  retry={() => setSearchNonce((value) => value + 1)}
                />
              ) : null}
              {!loading && !searchText && !listError && !roots.length ? (
                <EmptyState
                  title="还没有多 Agent 任务"
                  description="在会话里让 Agent 使用委派工具，或从运行列表打开一个父子运行。"
                  action={<Button size="sm" onClick={() => navigate("tasks")}>打开任务中心</Button>}
                />
              ) : null}
              {searchText && !searchBusy && !searchError && !visibleRoots.length ? (
                <EmptyState
                  title="没有匹配的历史任务"
                  description="搜索范围是当前账号的历史运行，可换一个任务标题、Agent 名称或运行 ID。"
                  action={<Button size="sm" variant="secondary" onClick={() => setQuery("")}>清除搜索</Button>}
                />
              ) : null}

              {visibleRoots.length ? (
                <>
                  <div className="acc-nav-label">TEAM RUNS <b>{visibleRoots.length}</b></div>
                  <ul className="acc-nav-list">
                    {displayedRoots.map((root) => {
                      const meta = runStatusMeta(root.status);
                      return (
                        <li key={root.run_id}>
                          <button
                            type="button"
                            className={root.run_id === activeRootId ? "acc-run-item active" : "acc-run-item"}
                            aria-current={root.run_id === activeRootId ? "true" : undefined}
                            onClick={() => void handleSelectRoot(root.run_id)}
                          >
                            <span className="acc-run-item-top">
                              <strong title={root.question ?? undefined}>{truncate(root.question, 28)}</strong>
                              <span className={`chip ${meta.tone}`}>{meta.label}</span>
                            </span>
                            <span className="acc-run-item-obj">
                              {root.agent_name || "多 Agent 任务"}
                            </span>
                            <span className="acc-run-item-meta">
                              #{shortId(root.run_id)} · {fmtDuration(root.created_at, root.updated_at)}
                            </span>
                          </button>
                        </li>
                      );
                    })}
                  </ul>
                  {displayedRoots.length < visibleRoots.length ||
                  (searchText ? searchHasMore : rootsHasMore) ? (
                    <div className="acc-nav-more">
                      <Button
                        size="sm"
                        variant="secondary"
                        disabled={loadingMoreRoots}
                        onClick={() => {
                          if (displayedRoots.length < visibleRoots.length) {
                            setRootLimit((limit) => limit + ROOT_PAGE_SIZE);
                          } else {
                            void loadMoreRoots();
                          }
                        }}
                      >
                        {displayedRoots.length < visibleRoots.length
                          ? `显示更多（还有 ${visibleRoots.length - displayedRoots.length} 条）`
                          : loadingMoreRoots
                            ? "正在加载更多任务…"
                            : "加载更多任务"}
                      </Button>
                      {moreRootsError ? (
                        <p className="acc-nav-note" role="alert">
                          加载更多任务失败：{moreRootsError}
                        </p>
                      ) : null}
                    </div>
                  ) : null}
                </>
              ) : null}

              {teamBoard ? (
                <>
                  <div className="acc-nav-label">TASKS <b>{filteredTasks.length}</b></div>
                  <ul className="acc-nav-list">
                    {filteredTasks.map((task) => {
                      const meta = statusMeta((task.status ?? "").toLowerCase());
                      const target = task.child_run_id;
                      return (
                        <li key={task.id} className="acc-task-group">
                          <button
                            type="button"
                            className={`acc-task-row${target && target === selectedRunId ? " active" : ""}`}
                            title={target ? task.instruction : "该任务尚未产生子运行"}
                            onClick={() => {
                              if (target) setSelectedRunId(target);
                              else if (activeRootId) setSelectedRunId(activeRootId);
                            }}
                          >
                            <span className="acc-task-key">{task.task_key}</span>
                            <span className="acc-task-name">{task.title}</span>
                            <span className={`acc-task-state ${meta.tone}`}>{meta.label}</span>
                          </button>
                          {task.worktree ? (
                            <div className="acc-task-wt" title={`${task.worktree.branch} · ${task.worktree.status}`}>
                              ⎇ {task.worktree.branch}
                            </div>
                          ) : null}
                        </li>
                      );
                    })}
                  </ul>
                  {!filteredTasks.length ? (
                    <p className="acc-nav-note">没有符合筛选条件的任务。</p>
                  ) : null}
                </>
              ) : childRuns.length ? (
                <>
                  <div className="acc-nav-label">执行节点 <b>{filteredChildren.length}</b></div>
                  <ul className="acc-nav-list">
                    {filteredChildren.map((run) => {
                      const meta = runStatusMeta(run.status);
                      return (
                        <li key={run.run_id}>
                          <button
                            type="button"
                            className={`acc-task-row${run.run_id === selectedRunId ? " active" : ""}`}
                            onClick={() => setSelectedRunId(run.run_id)}
                          >
                            <span className="acc-task-key">{run.child_sequence + 1}</span>
                            <span className="acc-task-name">{run.agent_name || truncate(run.question, 24)}</span>
                            <span className={`acc-task-state ${meta.tone}`}>{meta.label}</span>
                          </button>
                        </li>
                      );
                    })}
                  </ul>
                </>
              ) : null}
            </div>
            <footer className="acc-nav-foot">
              <i className={`acc-nav-dot ${conn.tone}`} aria-hidden="true" />
              <span>{conn.label}</span>
              <span className="acc-nav-runtime">Pegasus Runtime</span>
            </footer>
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
            focusMode={focusMode}
            onFocusModeChange={setFocusMode}
            onSelect={setSelectedRunId}
            onOpen={handleOpenRun}
            onRetry={() => (activeRootId ? void loadTree(activeRootId) : undefined)}
            onOpenTasks={() => navigate("tasks")}
          />
          <button
            type="button"
            className="acc-timeline-resizer"
            aria-label="调整执行时间线高度"
            title="拖动调整执行时间线高度"
            onPointerDown={beginTimelineResize}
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
            connection={streamConnection}
            error={stream.error || childError || null}
            onReconnect={reconnectStreams}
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
            runs={runs}
            entries={timelineEntries}
            connection={selectedConnection}
            streamError={selectedStreamError}
            teamBoard={teamBoard}
            onOpenRun={handleOpenRun}
            onOpenTrace={handleOpenTrace}
            onSelectRun={setSelectedRunId}
          />
        ) : null}
      </div>

      {streamRunIds.map((runId) => (
        <RunEventCollector
          key={runId}
          runId={runId}
          reconnectToken={childReconnectToken}
          onUpdate={handleChildUpdate}
        />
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
  reconnectToken,
  onUpdate,
}: {
  runId: string;
  reconnectToken: number;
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

  // 挂载时记录当前 token：之后页面手动重连才会触发一次新的订阅。
  const handledReconnectToken = useRef(reconnectToken);
  useEffect(() => {
    if (handledReconnectToken.current === reconnectToken) return;
    handledReconnectToken.current = reconnectToken;
    stream.reconnect();
  }, [reconnectToken, stream.reconnect]);

  useEffect(() => {
    onUpdate(runId, stream.items, stream.connection, stream.error);
  }, [runId, stream.items, stream.connection, stream.error, onUpdate]);

  return null;
}

/** 5 秒刷新里的增量合并：未变化的运行保持原对象，画布布局与 memo 不失效。 */
function mergeRuns(previous: AgentNode[], next: AgentNode[]): AgentNode[] {
  if (previous.length !== next.length) return next;
  let changed = false;
  const merged = next.map((run, index) => {
    const old = previous[index];
    if (old && old.run_id === run.run_id && sameRun(old, run)) return old;
    changed = true;
    return run;
  });
  return changed ? merged : previous;
}

function sameRun(a: AgentNode, b: AgentNode): boolean {
  return (
    a.run_id === b.run_id &&
    a.parent_run_id === b.parent_run_id &&
    a.root_run_id === b.root_run_id &&
    a.delegation_step_id === b.delegation_step_id &&
    a.child_sequence === b.child_sequence &&
    a.delegation_depth === b.delegation_depth &&
    a.agent_id === b.agent_id &&
    a.agent_name === b.agent_name &&
    a.status === b.status &&
    a.sandbox_profile === b.sandbox_profile &&
    a.question === b.question &&
    a.answer === b.answer &&
    a.error === b.error &&
    a.created_at === b.created_at &&
    a.updated_at === b.updated_at
  );
}

function matchesRun(run: AgentNode, text: string): boolean {
  return `${run.run_id} ${run.agent_name ?? ""} ${run.question ?? ""}`.toLowerCase().includes(text);
}

function isFailedStatus(status: string): boolean {
  return status === "failed" || status === "cancelled" || status === "canceled" || status === "blocked";
}

function truncate(value: string | null, max: number): string {
  const text = (value ?? "").replace(/\s+/g, " ").trim();
  if (!text) return "未命名任务";
  return text.length > max ? `${text.slice(0, max)}…` : text;
}

function shortId(value: string): string {
  return value.length > 8 ? value.slice(0, 8) : value;
}
