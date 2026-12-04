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

import { useCallback, useEffect, useMemo, useRef, useState } from "react";

import { fmtDuration, toast } from "../../ui";
import { useNavigate } from "../router";
import { AgentInspector } from "./agent-command-center/AgentInspector";
import { AgentTreeCanvas } from "./agent-command-center/AgentTreeCanvas";
import { ExecutionTimeline } from "./agent-command-center/ExecutionTimeline";
import {
  fetchActiveRootRuns,
  fetchRunEvents,
  fetchRunTree,
} from "./agent-command-center/api";
import type { AgentNode, ConnectionState, TimelineEntry } from "./agent-command-center/types";

const REFRESH_MS = 5_000;

export function AgentCommandCenterPage() {
  const navigate = useNavigate();
  const [roots, setRoots] = useState<AgentNode[]>([]);
  const [activeRootId, setActiveRootId] = useState<string | null>(null);
  const [runs, setRuns] = useState<AgentNode[]>([]);
  const [entries, setEntries] = useState<TimelineEntry[]>([]);
  const [selectedRunId, setSelectedRunId] = useState<string | null>(null);
  const [connection, setConnection] = useState<ConnectionState>("idle");
  const [filter, setFilter] = useState<"all" | "errors" | "tools">("all");
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  const lastSequenceRef = useRef(0);
  const timerRef = useRef<number | null>(null);

  const selectedNode = useMemo(
    () => runs.find((run) => run.run_id === selectedRunId) ?? null,
    [runs, selectedRunId],
  );

  const loadTree = useCallback(async (runId: string) => {
    try {
      const tree = await fetchRunTree(runId);
      setRuns(tree.runs ?? []);
      if (!selectedRunId) {
        setSelectedRunId(tree.root_run_id);
      }
      setError(null);
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "加载任务图失败");
    }
  }, [selectedRunId]);

  const loadEvents = useCallback(async (runId: string) => {
    try {
      const page = await fetchRunEvents(runId, lastSequenceRef.current, 200);
      if (page.entries.length) {
        setEntries((current) => {
          const seen = new Set(current.map((item) => `${item.run_id}:${item.sequence}`));
          const fresh = page.entries.filter(
            (item) => !seen.has(`${item.run_id}:${item.sequence}`),
          );
          return fresh.length ? [...current, ...fresh] : current;
        });
      }
      if (page.nextAfter !== null) lastSequenceRef.current = page.nextAfter;
      setConnection("live");
    } catch {
      // 事件拉取失败不阻断画布：下次轮询会补上。
      setConnection("reconnecting");
    }
  }, []);

  useEffect(() => {
    let cancelled = false;
    (async () => {
      setLoading(true);
      try {
        const list = await fetchActiveRootRuns(20);
        if (cancelled) return;
        setRoots(list);
        const first = list[0];
        if (first) {
          setActiveRootId(first.run_id);
          await loadTree(first.run_id);
          await loadEvents(first.run_id);
        }
      } catch (cause) {
        if (!cancelled) {
          setError(cause instanceof Error ? cause.message : "加载任务列表失败");
          toast("加载任务列表失败", "error");
        }
      } finally {
        if (!cancelled) setLoading(false);
      }
    })();
    return () => {
      cancelled = true;
    };
  }, [loadTree, loadEvents]);

  // 轮询增量事件 + 刷新任务树：并行子 Agent 会持续产生新节点。
  useEffect(() => {
    if (!activeRootId) return undefined;
    const tick = async () => {
      await loadEvents(activeRootId);
      await loadTree(activeRootId);
    };
    timerRef.current = window.setInterval(() => {
      void tick();
    }, REFRESH_MS);
    return () => {
      if (timerRef.current !== null) window.clearInterval(timerRef.current);
    };
  }, [activeRootId, loadEvents, loadTree]);

  const handleSelectRoot = useCallback(
    async (runId: string) => {
      setActiveRootId(runId);
      setSelectedRunId(runId);
      setEntries([]);
      lastSequenceRef.current = 0;
      await loadTree(runId);
      await loadEvents(runId);
    },
    [loadTree, loadEvents],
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

  return (
    <section className="view active acc-root">
      <header className="acc-header">
        <div>
          <h1>Agent 指挥中心</h1>
          <p className="acc-header-sub">
            多 Agent 任务编排、执行追踪与结果交付
            <span className={`acc-conn acc-conn-${connection}`}>
              {connection === "live" ? "实时" : connection === "reconnecting" ? "重连中" : connection === "polling" ? "轮询" : "未连接"}
            </span>
          </p>
        </div>
        <div className="acc-header-stats">
          <span className="chip">运行中 {runningCount}</span>
          <span className="chip ok">完成 {doneCount}</span>
          <span className="chip danger">失败 {failedCount}</span>
          {activeRootId ? <span className="acc-root-id">任务 {activeRootId.slice(0, 8)}</span> : null}
        </div>
      </header>

      <div className="acc-body">
        <nav className="acc-nav">
          <header className="acc-nav-head">
            <strong>任务</strong>
            <span className="acc-nav-count">{roots.length}</span>
          </header>
          {loading && !roots.length ? <p className="acc-empty">加载中…</p> : null}
          {error ? <p className="acc-empty danger">{error}</p> : null}
          {!loading && !roots.length && !error ? (
            <div className="ws-placeholder">
              <strong>还没有多 Agent 任务</strong>
              <p>在会话里让 Agent 使用委派工具，或从运行列表打开一个父子运行。</p>
            </div>
          ) : null}
          <ul className="acc-nav-list">
            {roots.map((root) => (
              <li key={root.run_id}>
                <button
                  type="button"
                  className={root.run_id === activeRootId ? "acc-nav-item active" : "acc-nav-item"}
                  onClick={() => void handleSelectRoot(root.run_id)}
                >
                  <span className="acc-nav-title">{truncate(root.question, 34)}</span>
                  <span className="acc-nav-meta">
                    {fmtDuration(root.created_at, root.updated_at)} · {root.status}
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
            onSelect={setSelectedRunId}
            onOpen={handleOpenRun}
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
