/**
 * 多 Agent 任务拓扑画布。
 *
 * 节点画的是「谁在做什么」，连线画的是「谁产出了谁」。四种关系不能混为一
 * 种线：父子委派是实线，依赖失败是红虚线。点击节点选中它，双击跳到该子运行
 * 的完整详情页。
 *
 * 没有引入 react-flow：当前布局是纯拓扑分层，不需要节点拖拽/连线编辑，
 * 手写 SVG 比新增一个画布依赖更可控。
 */

import { memo, useMemo, type MouseEvent } from "react";

import type { AgentNode, CanvasNodeLayout } from "./types";
import { isDone, isFailed, isRunning, layoutTree } from "./layout";

const NODE_WIDTH = 216;
const NODE_HEIGHT = 96;

interface Props {
  runs: AgentNode[];
  selectedRunId: string | null;
  onSelect: (runId: string) => void;
  onOpen: (runId: string) => void;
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

function NodeCard({
  item,
  selected,
  onSelect,
  onOpen,
}: {
  item: CanvasNodeLayout;
  selected: boolean;
  onSelect: (runId: string) => void;
  onOpen: (runId: string) => void;
}) {
  const { node } = item;
  const handleClick = (event: MouseEvent) => {
    event.stopPropagation();
    onSelect(node.run_id);
  };
  const handleDoubleClick = (event: MouseEvent) => {
    event.stopPropagation();
    onOpen(node.run_id);
  };
  return (
    <div
      className={`${statusClass(node.status)}${selected ? " selected" : ""}`}
      style={{ left: item.x, top: item.y, width: NODE_WIDTH, height: NODE_HEIGHT }}
      onClick={handleClick}
      onDoubleClick={handleDoubleClick}
      role="button"
      tabIndex={0}
      onKeyDown={(event) => {
        if (event.key === "Enter") onSelect(node.run_id);
      }}
      title={node.question ?? node.agent_name ?? node.run_id}
    >
      <div className="acc-node-head">
        <span className="acc-node-name">{node.agent_name || "未命名 Agent"}</span>
        <span className="acc-node-state">{shortStatus(node.status)}</span>
      </div>
      <div className="acc-node-task">{truncate(node.question, 64)}</div>
      <div className="acc-node-meta">
        <span>层级 {node.delegation_depth}</span>
        {node.sandbox_profile ? <span>{node.sandbox_profile}</span> : null}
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
  to: CanvasNodeLayout;
  failed: boolean;
  index: number;
}) {
  if (!from) return null;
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

function AgentTreeCanvasInner({ runs, selectedRunId, onSelect, onOpen }: Props) {
  const layout = useMemo(() => layoutTree(runs), [runs]);
  const byId = useMemo(() => {
    const map = new Map<string, CanvasNodeLayout>();
    for (const item of layout.nodes) map.set(item.node.run_id, item);
    return map;
  }, [layout.nodes]);

  if (!runs.length) {
    return (
      <div className="acc-canvas empty">
        <div className="ws-placeholder">
          <strong>还没有任务图</strong>
          <p>从左侧选择一个任务，或创建一个新的多 Agent 任务。</p>
        </div>
      </div>
    );
  }

  return (
    <div className="acc-canvas">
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
            to={byId.get(edge.to) ?? { node: runs[0], x: 0, y: 0, children: [] }}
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
          onSelect={onSelect}
          onOpen={onOpen}
        />
      ))}
    </div>
  );
}

export const AgentTreeCanvas = memo(AgentTreeCanvasInner);
