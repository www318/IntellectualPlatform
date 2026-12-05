/**
 * 协作任务依赖图的纯布局计算。
 *
 * 后端给的是 `tasks[].spec.depends_on` 与任务状态，不给坐标。这里按依赖
 * 层级分列：没有前置任务的在左，依赖越深越靠右。成环或缺失依赖不会让
 * 任务消失，最坏情况是同层堆叠。
 */

export const GRAPH_NODE_WIDTH = 200;
export const GRAPH_NODE_HEIGHT = 64;

const COLUMN_GAP = 56;
const ROW_GAP = 40;
const PADDING = 16;

export interface DependencyNodeInput {
  id: string;
  title: string;
  status: string;
  dependsOn: string[];
}

export interface DependencyNodeLayout {
  id: string;
  title: string;
  status: string;
  level: number;
  x: number;
  y: number;
}

export interface DependencyEdge {
  from: string;
  to: string;
}

export interface DependencyGraphLayout {
  nodes: DependencyNodeLayout[];
  edges: DependencyEdge[];
  width: number;
  height: number;
}

export function layoutDependencyGraph(tasks: DependencyNodeInput[]): DependencyGraphLayout {
  const ids = new Set(tasks.map((task) => task.id));
  const dependsOn = new Map(
    tasks.map((task) => [task.id, task.dependsOn.filter((dep) => ids.has(dep))]),
  );
  const levels = new Map(tasks.map((task) => [task.id, 0]));

  // 迭代松弛求最长依赖路径；最多 tasks.length 轮，成环时会停在有限层级。
  for (let round = 0; round < tasks.length; round += 1) {
    let changed = false;
    for (const task of tasks) {
      for (const dep of dependsOn.get(task.id) ?? []) {
        const next = Math.min(tasks.length - 1, (levels.get(dep) ?? 0) + 1);
        if (next > (levels.get(task.id) ?? 0)) {
          levels.set(task.id, next);
          changed = true;
        }
      }
    }
    if (!changed) break;
  }

  const byLevel = new Map<number, DependencyNodeInput[]>();
  for (const task of tasks) {
    const level = levels.get(task.id) ?? 0;
    const list = byLevel.get(level) ?? [];
    list.push(task);
    byLevel.set(level, list);
  }

  const levelCount = Math.max(0, ...byLevel.keys()) + 1;
  const maxRows = Math.max(0, ...[...byLevel.values()].map((list) => list.length));
  const contentHeight = maxRows * (GRAPH_NODE_HEIGHT + ROW_GAP) - ROW_GAP;

  const nodes: DependencyNodeLayout[] = [];
  for (const [level, list] of [...byLevel.entries()].sort((a, b) => a[0] - b[0])) {
    const rowHeight = list.length * (GRAPH_NODE_HEIGHT + ROW_GAP) - ROW_GAP;
    const startY = PADDING + Math.max(0, (contentHeight - rowHeight) / 2);
    list.forEach((task, index) => {
      nodes.push({
        id: task.id,
        title: task.title,
        status: task.status,
        level,
        x: PADDING + level * (GRAPH_NODE_WIDTH + COLUMN_GAP),
        y: startY + index * (GRAPH_NODE_HEIGHT + ROW_GAP),
      });
    });
  }

  const edges: DependencyEdge[] = [];
  for (const task of tasks) {
    for (const dep of dependsOn.get(task.id) ?? []) {
      edges.push({ from: dep, to: task.id });
    }
  }

  return {
    nodes,
    edges,
    width: Math.max(levelCount, 1) * (GRAPH_NODE_WIDTH + COLUMN_GAP) - COLUMN_GAP + PADDING * 2,
    height: Math.max(contentHeight, GRAPH_NODE_HEIGHT) + PADDING * 2,
  };
}
