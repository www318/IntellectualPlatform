/**
 * 协作任务依赖图（只读）。
 *
 * 节点只来自 `CollaborationTask[]`，边只来自 `spec.depends_on`；不推断
 * 后端没有的关系。状态色与 Agent 拓扑共用同一套语义色。
 */

import { useMemo } from "react";

import type { CollaborationTask } from "../../types";
import {
  GRAPH_NODE_HEIGHT,
  GRAPH_NODE_WIDTH,
  layoutDependencyGraph,
  type DependencyNodeInput,
} from "./collaboration-graph";

interface Props {
  tasks: CollaborationTask[];
}

type Tone = "ok" | "danger" | "brand" | "warn";

export function CollaborationGraph({ tasks }: Props) {
  const inputs = useMemo<DependencyNodeInput[]>(
    () =>
      tasks.map((task) => ({
        id: task.spec.task_id,
        title: task.spec.title || task.spec.task_id,
        status: task.status,
        dependsOn: task.spec.depends_on ?? [],
      })),
    [tasks],
  );
  const layout = useMemo(() => layoutDependencyGraph(inputs), [inputs]);
  const byId = useMemo(() => {
    const map = new Map<string, DependencyNodeInput>();
    for (const input of inputs) map.set(input.id, input);
    return map;
  }, [inputs]);

  const hasDependency = layout.edges.length > 0;
  if (!hasDependency) {
    return <p className="ep-muted">任务之间没有依赖关系，全部可并行执行。</p>;
  }

  return (
    <div
      className="collab-graph"
      style={{ width: layout.width, height: layout.height }}
      role="img"
      aria-label={`任务依赖图，${layout.nodes.length} 个任务，${layout.edges.length} 条依赖`}
    >
      <svg
        className="collab-graph-edges"
        width={layout.width}
        height={layout.height}
        aria-hidden="true"
      >
        {layout.edges.map((edge) => {
          const from = layout.nodes.find((node) => node.id === edge.from);
          const to = layout.nodes.find((node) => node.id === edge.to);
          if (!from || !to) return null;
          const x1 = from.x + GRAPH_NODE_WIDTH;
          const y1 = from.y + GRAPH_NODE_HEIGHT / 2;
          const x2 = to.x;
          const y2 = to.y + GRAPH_NODE_HEIGHT / 2;
          const mid = (x1 + x2) / 2;
          return (
            <path
              key={`${edge.from}->${edge.to}`}
              className={`collab-graph-edge${toneOf(to.status) === "danger" ? " is-failed" : ""}`}
              d={`M ${x1} ${y1} C ${mid} ${y1}, ${mid} ${y2}, ${x2} ${y2}`}
              fill="none"
            />
          );
        })}
      </svg>

      {layout.nodes.map((node) => {
        const tone = toneOf(node.status);
        return (
          <div
            key={node.id}
            className={`collab-graph-node is-${tone}`}
            style={{
              left: node.x,
              top: node.y,
              width: GRAPH_NODE_WIDTH,
              height: GRAPH_NODE_HEIGHT,
            }}
            title={node.title}
          >
            <span className="collab-graph-title">{node.title}</span>
            <span className="collab-graph-meta">
              {statusLabel(node.status)} · {byId.get(node.id)?.id}
            </span>
          </div>
        );
      })}
    </div>
  );
}

function toneOf(status: string): Tone {
  const value = status.toUpperCase();
  if (value.includes("FAIL") || value === "UNCERTAIN") return "danger";
  if (value === "SUCCEEDED" || value === "COMPLETED") return "ok";
  if (value === "RUNNING" || value === "IN_PROGRESS" || value === "CLAIMED") return "brand";
  return "warn";
}

function statusLabel(status: string): string {
  switch (status.toUpperCase()) {
    case "PENDING":
      return "待执行";
    case "ASSIGNED":
      return "已分配";
    case "QUEUED":
      return "排队中";
    case "CLAIMED":
      return "已认领";
    case "RUNNING":
    case "IN_PROGRESS":
      return "执行中";
    case "SUCCEEDED":
    case "COMPLETED":
      return "已完成";
    case "FAILED":
      return "失败";
    case "SKIPPED":
      return "已跳过";
    case "CANCELLED":
      return "已取消";
    default:
      return status || "未知";
  }
}
