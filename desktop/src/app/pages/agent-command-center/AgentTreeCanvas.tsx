/**
 * 多 Agent 任务拓扑画布。
 *
 * 节点画的是「谁在做什么」，连线画的是「谁产出了谁」。四种关系不能混为一
 * 种线：父子委派是实线，依赖失败是红虚线。点击节点选中它，双击跳到该子运行
 * 的完整详情页。
 *
 * 没有引入 react-flow：当前布局是纯拓扑分层，不需要节点拖拽/连线编辑，
 * 手写 SVG 比新增一个画布依赖更可控。
 *
 * 键盘：节点采用 roving tabIndex，Tab 只停在当前选中节点；方向键在拓扑里移动
 * （← 父运行、→ 首个子运行、↑↓ 按纵向顺序、Home/End 首尾），Enter/Space 选中。
 */

import {
  memo,
  useCallback,
  useEffect,
  useMemo,
  useRef,
  useState,
  type KeyboardEvent,
  type MouseEvent,
  type PointerEvent as ReactPointerEvent,
} from "react";

import { Button, EmptyState, ErrorState, LoadingState } from "../../ui";
import { fmtDuration } from "../../../ui";
import type { AgentNode, CanvasNodeLayout } from "./types";
import { isDone, isFailed, isRunning, layoutTree } from "./layout";

const NODE_WIDTH = 216;
const NODE_HEIGHT = 96;
const MIN_ZOOM = 0.5;
const MAX_ZOOM = 1.5;
const ZOOM_STEP = 0.1;

interface Props {
  runs: AgentNode[];
  selectedRunId: string | null;
  /** 最近有新事件的运行，仅用于短暂高亮，不改变选中。 */
  liveRunId?: string | null;
  loading?: boolean;
  error?: string | null;
  onSelect: (runId: string) => void;
  onOpen: (runId: string) => void;
  onRetry?: () => void;
  onOpenTasks?: () => void;
}

function statusClass(status: string): string {
  if (isFailed(status)) return "acc-node danger";
  if (isDone(status)) return "acc-node ok";
  if (isRunning(status)) return "acc-node running";
  return "acc-node waiting";
}

function shortStatus(status: string): string {
  const labels: Record<string, string> = {
    queued: "排队中",
    running: "执行中",
    in_progress: "执行中",
    completed: "已完成",
    succeeded: "已完成",
    replayed: "已复用",
    failed: "失败",
    cancelled: "已取消",
    canceled: "已取消",
    blocked: "已阻塞",
    waiting_approval: "待审批",
    waiting_input: "待输入",
    paused: "已暂停",
    partially_succeeded: "部分成功",
  };
  return labels[status] ?? status;
}

interface NodeCardProps {
  item: CanvasNodeLayout;
  selected: boolean;
  live: boolean;
  tabbable: boolean;
  onSelect: (runId: string) => void;
  onOpen: (runId: string) => void;
  onMove: (runId: string | null, key?: "ArrowUp" | "ArrowDown" | "Home" | "End") => void;
  register: (runId: string, node: HTMLDivElement | null) => void;
}

function dotClass(status: string): string {
  if (isFailed(status)) return "is-danger";
  if (isDone(status)) return "is-ok";
  if (isRunning(status)) return "is-brand";
  return "is-warn";
}

function NodeCard({ item, selected, live, tabbable, onSelect, onOpen, onMove, register }: NodeCardProps) {
  const { node } = item;
  const handleClick = (event: MouseEvent) => {
    event.stopPropagation();
    onSelect(node.run_id);
  };
  const handleDoubleClick = (event: MouseEvent) => {
    event.stopPropagation();
    onOpen(node.run_id);
  };
  const handleKeyDown = (event: KeyboardEvent<HTMLDivElement>) => {
    if (event.key === "Enter" || event.key === " ") {
      event.preventDefault();
      onSelect(node.run_id);
      return;
    }
    if (event.key === "ArrowLeft") {
      event.preventDefault();
      if (node.parent_run_id) onMove(node.parent_run_id);
      return;
    }
    if (event.key === "ArrowRight") {
      event.preventDefault();
      const child = item.children[0];
      if (child) onMove(child);
      return;
    }
    if (event.key === "ArrowUp" || event.key === "ArrowDown" || event.key === "Home" || event.key === "End") {
      event.preventDefault();
      onMove(null, event.key);
    }
  };

  return (
    <div
      ref={(element) => register(node.run_id, element)}
      className={`${statusClass(node.status)}${selected ? " selected" : ""}${live ? " live" : ""}`}
      style={{ left: item.x, top: item.y, width: NODE_WIDTH, height: NODE_HEIGHT }}
      onClick={handleClick}
      onDoubleClick={handleDoubleClick}
      onKeyDown={handleKeyDown}
      role="button"
      aria-pressed={selected}
      aria-label={`${node.agent_name || "未命名 Agent"}，${shortStatus(node.status)}，${truncate(node.question, 64)}`}
      tabIndex={tabbable ? 0 : -1}
      title={node.question ?? node.agent_name ?? node.run_id}
    >
      <div className="acc-node-head">
        <span className="acc-node-name">
          <i className={`acc-node-dot ${dotClass(node.status)}`} aria-hidden="true" />
          <span className="acc-node-name-text">{node.agent_name || "未命名 Agent"}</span>
        </span>
        <span className="acc-node-state">{shortStatus(node.status)}</span>
      </div>
      <div className="acc-node-task">{truncate(node.question, 64)}</div>
      <div className="acc-node-meta">
        <span>层级 {node.delegation_depth}</span>
        <span>{item.children.length ? `子 ${item.children.length}` : "叶子"}</span>
        <span>{fmtDuration(node.created_at, node.updated_at)}</span>
        <span className="acc-node-id">{shortId(node.run_id)}</span>
      </div>
    </div>
  );
}

function truncate(value: string | null, max: number): string {
  const text = (value ?? "").replace(/\s+/g, " ").trim();
  if (!text) return "—";
  return text.length > max ? `${text.slice(0, max)}…` : text;
}

function shortId(value: string): string {
  return value.length > 8 ? value.slice(0, 8) : value;
}

function Edge({
  from,
  to,
  failed,
  index,
}: {
  from: CanvasNodeLayout | undefined;
  to: CanvasNodeLayout | undefined;
  failed: boolean;
  index: number;
}) {
  if (!from || !to) return null;
  const x1 = from.x + NODE_WIDTH;
  const y1 = from.y + NODE_HEIGHT / 2;
  const x2 = to.x;
  const y2 = to.y + NODE_HEIGHT / 2;
  const mid = (x1 + x2) / 2;
  return (
    <path
      key={`${from.node.run_id}-${to.node.run_id}-${index}`}
      className={failed ? "acc-edge failed" : "acc-edge"}
      d={`M ${x1} ${y1} C ${mid} ${y1}, ${mid} ${y2}, ${x2} ${y2}`}
      fill="none"
    />
  );
}

function AgentTreeCanvasInner({
  runs,
  selectedRunId,
  liveRunId = null,
  loading = false,
  error = null,
  onSelect,
  onOpen,
  onRetry,
  onOpenTasks,
}: Props) {
  const layout = useMemo(() => layoutTree(runs), [runs]);
  const scrollRef = useRef<HTMLDivElement | null>(null);
  const [zoom, setZoom] = useState(1);
  const zoomBy = useCallback((delta: number) => {
    setZoom((current) => clampZoom(current + delta));
  }, []);
  const fit = useCallback(() => {
    const element = scrollRef.current;
    if (!element || !layout.width || !layout.height) return;
    const next = Math.min(
      (element.clientWidth - 48) / layout.width,
      (element.clientHeight - 48) / layout.height,
      1,
    );
    setZoom(clampZoom(next));
  }, [layout.width, layout.height]);
  const byId = useMemo(() => {
    const map = new Map<string, CanvasNodeLayout>();
    for (const item of layout.nodes) map.set(item.node.run_id, item);
    return map;
  }, [layout.nodes]);

  // 缩放时保持视口中心不动，否则放大后用户会丢失刚才看的位置。
  const previousZoom = useRef(zoom);
  useEffect(() => {
    const element = scrollRef.current;
    if (!element || previousZoom.current === zoom) {
      previousZoom.current = zoom;
      return;
    }
    const ratio = zoom / previousZoom.current;
    previousZoom.current = zoom;
    scrollTo(element, {
      left: (element.scrollLeft + element.clientWidth / 2) * ratio - element.clientWidth / 2,
      top: (element.scrollTop + element.clientHeight / 2) * ratio - element.clientHeight / 2,
      behavior: "auto",
    });
  }, [zoom]);

  // 切换任务树时自动适配一次；同一棵树的 5 秒刷新不能重置用户缩放。
  // 首帧的网格宽度可能还没稳定（Inspector/导航仍在布局），此时适配会得到
  // 一个偏小的比例；用 ResizeObserver 等到画布有可用尺寸后再适配一次。
  const fittedKey = useRef<string | null>(null);
  useEffect(() => {
    const key = runs[0]?.root_run_id ?? runs[0]?.run_id ?? "";
    if (!key || fittedKey.current === key) return undefined;
    const element = scrollRef.current;
    if (!element) return undefined;

    const tryFit = () => {
      if (element.clientWidth < 160 || element.clientHeight < 120) return false;
      fittedKey.current = key;
      fit();
      return true;
    };
    if (tryFit()) return undefined;

    // jsdom 等环境没有 ResizeObserver：退回一次即时适配，避免测试环境报错。
    if (typeof ResizeObserver === "undefined") {
      fittedKey.current = key;
      fit();
      return undefined;
    }

    const observer = new ResizeObserver(() => {
      if (tryFit()) observer.disconnect();
    });
    observer.observe(element);
    return () => observer.disconnect();
  }, [runs, fit]);

  const centerOn = useCallback(
    (runId: string, behavior: ScrollBehavior = "smooth") => {
      const element = scrollRef.current;
      const item = byId.get(runId);
      if (!element || !item) return;
      scrollTo(element, {
        left: item.x * zoom + (NODE_WIDTH * zoom - element.clientWidth) / 2,
        top: item.y * zoom + (NODE_HEIGHT * zoom - element.clientHeight) / 2,
        behavior,
      });
    },
    [byId, zoom],
  );

  // 从时间线或 Inspector 改了选中时，只有节点不在视口内才滚动，避免抢视线。
  const ensureVisible = useCallback(
    (runId: string) => {
      const element = scrollRef.current;
      const item = byId.get(runId);
      if (!element || !item) return;
      const left = item.x * zoom;
      const top = item.y * zoom;
      const width = NODE_WIDTH * zoom;
      const height = NODE_HEIGHT * zoom;
      const outsideX = left < element.scrollLeft || left + width > element.scrollLeft + element.clientWidth;
      const outsideY = top < element.scrollTop || top + height > element.scrollTop + element.clientHeight;
      if (outsideX || outsideY) centerOn(runId);
    },
    [byId, centerOn, zoom],
  );

  useEffect(() => {
    if (selectedRunId) ensureVisible(selectedRunId);
  }, [selectedRunId, ensureVisible]);

  const [panning, setPanning] = useState(false);
  const beginPan = useCallback((event: ReactPointerEvent<HTMLDivElement>) => {
    if (event.button !== 0) return;
    const target = event.target as HTMLElement;
    if (target.closest(".acc-node, .acc-canvas-toolbar")) return;
    const element = scrollRef.current;
    if (!element) return;
    event.preventDefault();
    const start = { x: event.clientX, y: event.clientY, left: element.scrollLeft, top: element.scrollTop };
    setPanning(true);
    const onMove = (move: PointerEvent) => {
      element.scrollLeft = start.left - (move.clientX - start.x);
      element.scrollTop = start.top - (move.clientY - start.y);
    };
    const onUp = () => {
      setPanning(false);
      window.removeEventListener("pointermove", onMove);
      window.removeEventListener("pointerup", onUp);
    };
    window.addEventListener("pointermove", onMove);
    window.addEventListener("pointerup", onUp);
  }, []);

  const onCanvasKeyDown = useCallback(
    (event: KeyboardEvent<HTMLDivElement>) => {
      if ((event.target as HTMLElement).closest(".acc-node")) return;
      if (event.key === "+" || event.key === "=") {
        event.preventDefault();
        zoomBy(ZOOM_STEP);
      } else if (event.key === "-") {
        event.preventDefault();
        zoomBy(-ZOOM_STEP);
      } else if (event.key === "0") {
        event.preventDefault();
        fit();
      }
    },
    [fit, zoomBy],
  );

  // 键盘纵向移动按视觉位置排序，而不是按接口返回顺序。
  const ordered = useMemo(
    () => [...layout.nodes].sort((a, b) => a.y - b.y || a.x - b.x),
    [layout.nodes],
  );
  const refs = useRef<Record<string, HTMLDivElement | null>>({});
  const register = useCallback((runId: string, node: HTMLDivElement | null) => {
    refs.current[runId] = node;
  }, []);

  const move = useCallback(
    (runId: string | null, key?: "ArrowUp" | "ArrowDown" | "Home" | "End") => {
      let target: string | undefined;
      if (runId) {
        target = runId;
      } else {
        const index = ordered.findIndex((item) => item.node.run_id === selectedRunId);
        if (key === "Home") target = ordered[0]?.node.run_id;
        else if (key === "End") target = ordered[ordered.length - 1]?.node.run_id;
        else if (key === "ArrowUp") target = ordered[Math.max(0, index - 1)]?.node.run_id;
        else if (key === "ArrowDown") target = ordered[Math.min(ordered.length - 1, index + 1)]?.node.run_id;
      }
      if (!target) return;
      onSelect(target);
      refs.current[target]?.focus();
    },
    [ordered, selectedRunId, onSelect],
  );

  if (error) {
    return (
      <div className="acc-canvas empty">
        <ErrorState title="任务图加载失败" message={error} retry={onRetry} />
      </div>
    );
  }

  if (loading) {
    return (
      <div className="acc-canvas empty">
        <LoadingState rows={4} label="正在加载任务图" />
      </div>
    );
  }

  if (!runs.length) {
    return (
      <div className="acc-canvas empty">
        <EmptyState
          title="还没有任务图"
          description="从左侧选择一个任务，或创建一个新的多 Agent 任务。"
          action={onOpenTasks ? <Button size="sm" onClick={onOpenTasks}>打开任务中心</Button> : undefined}
        />
      </div>
    );
  }

  const focusableId = runs.some((run) => run.run_id === selectedRunId)
    ? selectedRunId
    : ordered[0]?.node.run_id ?? null;

  return (
    <div className="acc-canvas" role="group" aria-label="Agent 任务拓扑">
      <div className="acc-canvas-toolbar" role="group" aria-label="画布缩放">
        <Button
          size="sm"
          aria-label="缩小画布"
          disabled={zoom <= MIN_ZOOM}
          onClick={() => zoomBy(-ZOOM_STEP)}
        >
          −
        </Button>
        <span className="acc-canvas-zoom-value" aria-live="polite">{Math.round(zoom * 100)}%</span>
        <Button
          size="sm"
          aria-label="放大画布"
          disabled={zoom >= MAX_ZOOM}
          onClick={() => zoomBy(ZOOM_STEP)}
        >
          ＋
        </Button>
        <Button size="sm" onClick={fit}>适配</Button>
        <Button
          size="sm"
          disabled={!selectedRunId || !byId.has(selectedRunId)}
          onClick={() => selectedRunId && centerOn(selectedRunId)}
        >
          定位
        </Button>
      </div>

      <div
        className={`acc-canvas-scroll${panning ? " panning" : ""}`}
        ref={scrollRef}
        tabIndex={0}
        aria-label="任务拓扑画布，可拖动平移，加减号缩放，0 适配窗口"
        onPointerDown={beginPan}
        onKeyDown={onCanvasKeyDown}
      >
        <div
          className="acc-canvas-content"
          style={{ width: layout.width * zoom, height: layout.height * zoom }}
        >
          <div
            className="acc-canvas-zoom"
            style={{ width: layout.width, height: layout.height, transform: `scale(${zoom})` }}
          >
            <svg
              className="acc-canvas-edges"
              width={layout.width}
              height={layout.height}
              aria-hidden="true"
            >
              {layout.edges.map((edge, index) => (
                <Edge
                  key={`${edge.from}->${edge.to}`}
                  from={byId.get(edge.from)}
                  to={byId.get(edge.to)}
                  failed={edge.failed}
                  index={index}
                />
              ))}
            </svg>
            {layout.nodes.map((item) => (
              <NodeCard
                key={item.node.run_id}
                item={item}
                selected={item.node.run_id === selectedRunId}
                live={item.node.run_id === liveRunId}
                tabbable={item.node.run_id === focusableId}
                onSelect={onSelect}
                onOpen={onOpen}
                onMove={move}
                register={register}
              />
            ))}
          </div>
        </div>
      </div>

      <div className="acc-canvas-legend" aria-label="拓扑图例">
        <span className="acc-legend-item"><i className="acc-legend-dot is-brand" />执行中</span>
        <span className="acc-legend-item"><i className="acc-legend-dot is-ok" />已完成</span>
        <span className="acc-legend-item"><i className="acc-legend-dot is-warn" />等待</span>
        <span className="acc-legend-item"><i className="acc-legend-dot is-danger" />失败</span>
        <span className="acc-legend-item"><i className="acc-legend-line" />委派</span>
        <span className="acc-legend-item"><i className="acc-legend-line is-failed" />委派失败</span>
      </div>
    </div>
  );
}

function clampZoom(value: number): number {
  const rounded = Math.round(value * 10) / 10;
  return Math.min(MAX_ZOOM, Math.max(MIN_ZOOM, rounded));
}

/** jsdom 与部分 WebView 没实现 scrollTo 的选项对象，失败时退回直接赋值。 */
function scrollTo(element: HTMLElement, options: ScrollToOptions): void {
  try {
    element.scrollTo(options);
  } catch {
    element.scrollLeft = options.left ?? element.scrollLeft;
    element.scrollTop = options.top ?? element.scrollTop;
  }
}

export const AgentTreeCanvas = memo(AgentTreeCanvasInner);
