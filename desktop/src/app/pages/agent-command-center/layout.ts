/**
 * 把扁平的运行列表排成画布坐标。
 *
 * 后端只给父子关系，不给坐标——布局是前端的事。这里用拓扑分层：
 * 同一深度的节点排在一列，列内按 child_sequence 排序。
 * 这样父在左、子在右，委派关系一眼可见，也和后端 DAG 分层的语义一致。
 */

import type { AgentNode, CanvasNodeLayout } from "./types";

const COLUMN_WIDTH = 240;
const ROW_HEIGHT = 104;
const PADDING = 24;

export interface TreeLayout {
  nodes: CanvasNodeLayout[];
  edges: Array<{ from: string; to: string; failed: boolean }>;
  width: number;
  height: number;
}

export function layoutTree(runs: AgentNode[]): TreeLayout {
  const byId = new Map<string, AgentNode>();
  for (const run of runs) byId.set(run.run_id, run);

  // 子节点按 (depth, child_sequence) 排，保证同一父节点的子节点顺序稳定。
  const childrenOf = new Map<string, AgentNode[]>();
  for (const run of runs) {
    if (!run.parent_run_id || !byId.has(run.parent_run_id)) continue;
    const list = childrenOf.get(run.parent_run_id) ?? [];
    list.push(run);
    childrenOf.set(run.parent_run_id, list);
  }
  for (const list of childrenOf.values()) {
    list.sort((a, b) => a.child_sequence - b.child_sequence || compareTime(a.created_at, b.created_at));
  }

  // 可能有多棵树：根运行一个，另外还有找不到父的孤立节点。
  // 任何一个节点都不能被丢掉——画布上少一个 Agent 比排得丑严重得多。
  const roots = runs.filter((run) => !run.parent_run_id || !byId.has(run.parent_run_id));
  const positions = new Map<string, { x: number; y: number; children: string[] }>();
  if (!runs.length) return { nodes: [], edges: [], width: PADDING * 2, height: PADDING * 2 };

  // 深度优先占位，再按层横向铺开：宽树不会挤成一列。
  let nextRow = 0;
  const placed = new Set<string>();
  const place = (node: AgentNode, depth: number): number => {
    if (placed.has(node.run_id)) return nextRow - 1;
    placed.add(node.run_id);
    const kids = (childrenOf.get(node.run_id) ?? []).filter((child) => !placed.has(child.run_id));
    const childRows = kids.map((child) => place(child, depth + 1));
    const row = childRows.length
      ? Math.round((childRows[0] + childRows[childRows.length - 1]) / 2)
      : nextRow++;
    positions.set(node.run_id, {
      x: PADDING + depth * COLUMN_WIDTH,
      y: PADDING + row * ROW_HEIGHT,
      children: kids.map((child) => child.run_id),
    });
    return row;
  };
  for (const root of roots) place(root, 0);
  // 兜底：成环或被上游漏掉的节点也要排出来，而不是从画布上消失。
  for (const run of runs) {
    if (!placed.has(run.run_id)) place(run, 0);
  }

  const nodes: CanvasNodeLayout[] = [];
  const edges: TreeLayout["edges"] = [];
  for (const run of runs) {
    const position = positions.get(run.run_id);
    if (!position) continue;
    nodes.push({
      node: run,
      x: position.x,
      y: position.y,
      children: position.children,
    });
    if (run.parent_run_id && positions.has(run.parent_run_id)) {
      edges.push({
        from: run.parent_run_id,
        to: run.run_id,
        failed: isFailed(run.status),
      });
    }
  }

  const maxX = nodes.reduce((max, item) => Math.max(max, item.x), 0);
  const maxY = nodes.reduce((max, item) => Math.max(max, item.y), 0);
  return {
    nodes,
    edges,
    width: maxX + COLUMN_WIDTH,
    height: maxY + ROW_HEIGHT + PADDING,
  };
}

export function isFailed(status: string): boolean {
  return status === "failed" || status === "cancelled" || status === "canceled" || status === "blocked";
}

export function isRunning(status: string): boolean {
  return status === "running" || status === "in_progress" || status === "queued";
}

export function isDone(status: string): boolean {
  return status === "completed" || status === "succeeded" || status === "replayed";
}

function compareTime(a: string | null, b: string | null): number {
  const left = a ? new Date(a).getTime() : 0;
  const right = b ? new Date(b).getTime() : 0;
  return left - right;
}
