/**
 * 运行血缘的文本树。
 *
 * 指挥中心用画布表达拓扑，任务详情和窄面板需要的是一棵可扫描的树：
 * 每一行是一个 Run，缩进表达委派深度，状态点复用同一套状态色。
 * 数据仍然来自 `GET /runs/{id}/tree` 的扁平列表，前端只负责排版。
 */

import { useMemo } from "react";

import { runStatusMeta } from "../../../ui";
import type { AgentNode } from "./types";

interface Props {
  runs: AgentNode[];
  selectedRunId?: string | null;
  onSelect?: (runId: string) => void;
  onOpen?: (runId: string) => void;
}

interface TreeNode {
  node: AgentNode;
  depth: number;
}

export function RunTree({ runs, selectedRunId = null, onSelect, onOpen }: Props) {
  const rows = useMemo(() => flattenTree(runs), [runs]);

  if (!rows.length) {
    return <p className="muted-box">没有可展示的运行记录。</p>;
  }

  return (
    <ul className="acc-run-tree" aria-label="运行树">
      {rows.map(({ node, depth }) => {
        const meta = runStatusMeta(node.status);
        const selected = node.run_id === selectedRunId;
        return (
          <li key={node.run_id}>
            <button
              type="button"
              className={`acc-run-row${selected ? " selected" : ""}`}
              style={{ paddingLeft: 8 + depth * 16 }}
              aria-current={selected ? "true" : undefined}
              onClick={() => {
                if (onSelect) onSelect(node.run_id);
                else onOpen?.(node.run_id);
              }}
              onDoubleClick={() => {
                if (onSelect) onOpen?.(node.run_id);
              }}
            >
              <i className={`acc-run-dot${meta.tone ? ` is-${meta.tone}` : ""}`} aria-hidden="true" />
              <span className="acc-run-main">
                <span className="acc-run-title">
                  {node.agent_name || "未命名 Agent"}
                  <span className="acc-run-status">{meta.label}</span>
                </span>
                <span className="acc-run-question">{truncate(node.question, 72)}</span>
              </span>
              <span className="acc-run-id" title={node.run_id}>{node.run_id.slice(0, 8)}</span>
            </button>
          </li>
        );
      })}
    </ul>
  );
}

/** 按父子关系展开成行，再用深度控制缩进；孤立节点也会保留。 */
export function flattenTree(runs: AgentNode[]): TreeNode[] {
  const byId = new Map(runs.map((run) => [run.run_id, run]));
  const childrenOf = new Map<string, AgentNode[]>();
  for (const run of runs) {
    if (!run.parent_run_id || !byId.has(run.parent_run_id)) continue;
    const list = childrenOf.get(run.parent_run_id) ?? [];
    list.push(run);
    childrenOf.set(run.parent_run_id, list);
  }
  for (const list of childrenOf.values()) {
    list.sort((a, b) => a.child_sequence - b.child_sequence || time(a.created_at) - time(b.created_at));
  }

  const rows: TreeNode[] = [];
  const placed = new Set<string>();
  const visit = (node: AgentNode, depth: number) => {
    if (placed.has(node.run_id)) return;
    placed.add(node.run_id);
    rows.push({ node, depth });
    for (const child of childrenOf.get(node.run_id) ?? []) visit(child, depth + 1);
  };

  for (const run of runs) {
    if (!run.parent_run_id || !byId.has(run.parent_run_id)) visit(run, 0);
  }
  // 成环或被上游漏掉的节点也要展示，而不是从树上消失。
  for (const run of runs) visit(run, 0);
  return rows;
}

function time(value: string | null): number {
  if (!value) return 0;
  const parsed = new Date(value).getTime();
  return Number.isNaN(parsed) ? 0 : parsed;
}

function truncate(value: string | null, max: number): string {
  const text = (value ?? "").replace(/\s+/g, " ").trim();
  if (!text) return "未命名任务";
  return text.length > max ? `${text.slice(0, max)}…` : text;
}
